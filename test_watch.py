import unittest
from unittest.mock import Mock
from rbx.api import RateLimited
from rbx.watch import sample


class WatchTests(unittest.TestCase):
    def test_second_batch_throttled(self):
        games = [dict(place=str(i+500), universe=str(i)) for i in range(1,92)]
        state = dict(games=games, rows=[])
        client = Mock()
        valid = [dict(id=i, rootPlaceId=i+500, playing=i-1) for i in range(1,51)]
        client.games.side_effect = [valid[::-1], RateLimited("HTTP 429")]
        self.assertEqual(sample(state, client, 7200), 50)
        self.assertEqual(client.games.call_count, 2)
        self.assertEqual(state["rows"][0][1], list(range(50)) + [None]*41)

    def test_reject_place_mismatch_and_placeholders(self):
        state = dict(games=[dict(place="100",universe="2")], rows=[[1,[4]]])
        client = Mock()
        client.games.return_value = [dict(id=2,rootPlaceId=200,playing=2),
                                     dict(id=2,rootPlaceId=100,playing=-1),
                                     dict(id=0,rootPlaceId=0,playing=0)]
        now = 31*86400
        self.assertEqual(sample(state, client, now), 0)
        self.assertEqual(state["rows"], [[now,[None]]])
        with self.assertRaises(ValueError):
            sample(state, client, now)
