"""Checks for the optional third Roblox detail request."""
import copy
from collections import Counter
import json
from unittest import TestCase
from unittest.mock import Mock

from rbx import keywords, watch
from rbx.api import RateLimited
from test_rotation import phrases, response, search


class ExtraBatchTests(TestCase):
    def setUp(self):
        self.state = dict(games=[dict(place=str(i), universe=str(10000+i))
                                 for i in range(1, 92)], rows=[])
        self.at = 7200
        watch.rotate(self.state, phrases(100), set(), self.at)
        self.pool = [search(200+20*i, 20, q=f"extra {i}") for i in range(10)]
        self.client = Mock()
        self.client.games.side_effect = response

    def run_batch(self):
        batch = watch.choose_batch(self.state, self.pool, set(), self.at)
        valid = watch.sample(self.state, self.client, self.at, batch)
        self.at += 3600
        return batch, valid

    def test_three_batches_diversity_and_no_repeat_until_cycle(self):
        original = copy.deepcopy(self.state["games"])
        seen = set()
        for i in range(4):
            batch, valid = self.run_batch()
            self.assertEqual(valid, 150)
            self.assertEqual(set(Counter(g["query"] for g in batch).values()), {5})
            self.assertEqual(len(batch), 50)
            self.assertEqual(len(self.state["rotation"]), 50*(i+1))
            self.assertTrue(seen.isdisjoint(g["place"] for g in batch))
            calls = self.client.games.call_args_list[-3:]
            self.assertEqual([len(call.args[0]) for call in calls], [50, 50, 50])
            self.assertEqual(set(calls[2].args[0]), {int(g["universe"]) for g in batch})
            seen.update(g["place"] for g in batch)
            if i == 0:
                first = copy.deepcopy(batch)
            self.state = json.loads(json.dumps(self.state))
        again, _ = self.run_batch()
        self.assertEqual(len(self.state["rotation"]), 200)
        self.assertEqual({g["place"] for g in first}, {g["place"] for g in again})
        self.assertTrue(all(len(g["readings"]) == 2 for g in again))
        self.assertEqual(self.state["games"], original)
        self.assertTrue(all(len(v)==91 for _, v in self.state["rows"]))
        self.assertEqual(len(self.state["trials"]), 9)
        self.assertTrue(all(len(g["readings"])==5 for g in self.state["trials"]))

    def test_threshold_freshness_and_identity_exclusions(self):
        s = self.state
        row = search(500, 9)
        row["games"]["500"][1] = 9
        row["games"]["501"][1] = 10
        row["universes"]["502"] = s["games"][0]["universe"]
        row["universes"]["503"] = s["trials"][0]["universe"]
        row["universes"]["504"] = row["universes"]["505"]
        row["universes"]["506"] = "0"
        newer = search(507, 1, ts=self.at+1, q="newer")
        newer["games"]["507"][1] = 0
        rows = [row, newer, search(1,1), search(115,1), search(700,ts=self.at+100)]
        batch = watch.choose_batch(s, rows, {"508"}, self.at+1)
        self.assertEqual(len(batch), 2)
        self.assertEqual({g["universe"] for g in batch}, {"10501","10505"})
        self.assertEqual(watch.choose_batch(s, rows, set(), self.at+4*watch.DAY), [])

    def test_recovery_from_low_count_and_pruning(self):
        self.pool = [search(500, 1)]
        self.client.games.side_effect = lambda ids: [dict(r, playing=8) for r in response(ids)]
        self.run_batch()
        self.assertEqual(self.run_batch()[0], [])
        self.pool = [search(500, 1, ts=self.at)]
        batch, valid = self.run_batch()
        self.assertEqual((len(batch), valid), (1, 101))
        self.assertEqual(len(batch[0]["readings"]), 2)
        self.assertEqual(batch[0]["at"], 7200)
        self.at += 31*watch.DAY
        self.assertEqual(self.run_batch()[0], [])
        self.assertEqual(self.state["rotation"], [])

    def test_third_request_throttled_or_incomplete(self):
        def limited(ids):
            if min(ids) >= 10200:
                raise RateLimited("HTTP 429")
            return response(ids)
        self.client.games.side_effect = limited
        batch, valid = self.run_batch()
        self.assertEqual(valid, 100)
        self.assertTrue(all(g["readings"]==[[7200,None]] for g in batch))
        self.assertTrue(all(n is not None for n in self.state["rows"][0][1]))
        self.assertTrue(all(g["readings"][0][1] is not None for g in self.state["trials"]))
        self.client.games.side_effect = lambda ids: (response(ids) if min(ids)<10200 else
            [dict(id=ids[0], playing=34, rootPlaceId=1), dict(response(ids)[0], playing=0)])
        second, valid = self.run_batch()
        self.assertEqual(valid,101)
        self.assertEqual(sum(g["readings"][-1][1]==0 for g in second),1)
        self.assertEqual(sum(g["readings"][-1][1] is None for g in second),49)

    def test_throttle_in_core_or_empty_pool_skips_extra(self):
        self.client.games.side_effect = [response(list(range(10001,10051))), RateLimited()]
        _, valid = self.run_batch()
        self.assertEqual(valid,50)
        self.assertEqual(self.client.games.call_count,2)
        self.assertEqual(self.state["rotation"],[])
        self.pool = []
        self.client.games.side_effect = response
        self.assertEqual(self.run_batch(), ([],100))
        self.assertEqual(self.client.games.call_count,4)

    def test_bad_search_items_cannot_displace_pins_or_break_id_matching(self):
        bad = search(500, 7)
        bad["universes"].update({"500": None, "501": "010501", "502": "x", "503": 4})
        bad["games"].update({"504": [], "505": ["bad", None], "506": ["bad", True]})
        self.pool = [bad, None, {}, dict(bad, universes=[]), search(600, 1)]
        batch, valid = self.run_batch()
        self.assertEqual([g["place"] for g in batch], ["600"])
        self.assertEqual(valid, 101)

    def test_all_keywords_rotate_once_before_repeating(self):
        rows = []
        for i in range(48):
            rows.append(dict(query=keywords.choose(rows), at=7200+i*3600))
        self.assertEqual(len({g["query"] for g in rows}),48)
        self.assertEqual(keywords.choose(rows), rows[0]["query"])
