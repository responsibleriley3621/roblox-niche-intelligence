import copy
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import Mock

from rbx import keywords, watch
from rbx.api import RateLimited


def search(start, number=10, ts=7200, q="escape"):
    return dict(at=ts, query=q,
                games={str(i): [f"Game {i}", i] for i in range(start, start+number)},
                universes={str(i): str(i+10000) for i in range(start, start+number)})


def response(batch):
    return [dict(id=u, rootPlaceId=u-10000, playing=u+1) for u in reversed(batch)]


class TrialTests(unittest.TestCase):
    def setUp(self):
        self.original = [dict(place=str(i), universe=str(i+10000)) for i in range(1, 92)]
        self.state = dict(games=copy.deepcopy(self.original), rows=[[1, list(range(91))]])
        self.client = Mock()
        self.client.games.side_effect = response

    def test_two_batches_and_rollover(self):
        s = self.state
        watch.rotate(s, [search(100, 18)], set(), 7200)
        self.assertEqual(watch.sample(s, self.client, 7200), 100)
        before = copy.deepcopy(s["trials"])
        self.assertEqual(len(before), 9)
        self.assertEqual([len(c.args[0]) for c in self.client.games.call_args_list], [50,50])
        self.assertEqual(s["games"], self.original)
        self.assertEqual(s["rows"][0], [1, list(range(91))])
        self.assertEqual(s["rows"][1][1], list(range(10002, 10093)))
        for g in before:
            self.assertEqual(g["readings"], [[7200, int(g["universe"])+1]])
        watch.rotate(s, [search(200)], set(), 7200+watch.DAY-1)
        self.assertEqual(s["trials"], before)
        at = 7200+watch.DAY
        watch.rotate(s, [search(100, 18), search(200, ts=at)], set(), at)
        self.assertEqual(watch.sample(s, self.client, at), 100)
        self.assertEqual(len(s["trials"]), 18)
        for g, old in zip(s["trials"], before):
            self.assertEqual(g, dict(old, ended=at))
        for g in s["trials"][9:]:
            self.assertGreaterEqual(int(g["place"]), 200)
            self.assertEqual(g["readings"], [[at, int(g["universe"])+1]])
        self.assertEqual(s["games"], self.original)
        self.assertTrue(all(len(v)==91 for _,v in s["rows"]))
        later = at+31*watch.DAY
        watch.rotate(s, [search(200, ts=later), search(109,9,ts=later)], set(), later)
        self.assertFalse(any(g["place"] in {x["place"] for x in before} for g in s["trials"]))

    def test_ignore_listed_pinned_duplicate_stale_and_legacy(self):
        q = search(90, 8)
        q["universes"]["92"] = self.original[0]["universe"]
        q["universes"]["93"] = q["universes"]["94"]
        q["universes"]["95"] = "0"
        legacy = search(100)
        del legacy["universes"]
        watch.rotate(self.state, [legacy, search(200,ts=0), q], {"96"}, 7200)
        places = [g["place"] for g in self.state["trials"]]
        self.assertEqual(len(places), 9)
        self.assertFalse(set(places)&{"90","91","92","95","96","100"})
        self.assertEqual(len(set(places)&{"93","94"}), 1)
        empty = dict(games=self.original, rows=[])
        watch.rotate(empty,[legacy, q],set(),7200+4*watch.DAY)
        self.assertEqual(empty["trials"], [])

    def test_partial_rate_limit_and_empty_pool(self):
        watch.rotate(self.state,[search(100)],set(),7200)
        self.client.games.side_effect = [response(list(range(10001, 10051))), RateLimited()]
        self.assertEqual(watch.sample(self.state,self.client,7200),50)
        self.assertTrue(all(g["readings"]==[[7200,None]] for g in self.state["trials"]))
        watch.rotate(self.state, [], set(), 7200+watch.DAY)
        self.client.games.side_effect = response
        self.assertEqual(watch.sample(self.state,self.client,7200+watch.DAY),91)

    def test_search_keeps_universe_without_extra_calls(self):
        with tempfile.TemporaryDirectory() as folder:
            client = Mock()
            client.search.return_value = ([dict(name="Test",playerCount=100,rootPlaceId=101,universeId=201),
                                           dict(name="Ad",playerCount=202,rootPlaceId=103,universeId=203,isSponsored=True)],1,False)
            keywords.capture(Path(folder), client)
            row, = keywords.recent(datetime.now(timezone.utc),Path(folder))
            self.assertEqual(row["universes"], {"101":"201"})
            self.assertEqual(row["games"], {"101":["Test",100]})
            self.assertEqual(len(client.mock_calls),1)
