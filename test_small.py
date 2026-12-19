import tempfile,unittest
from rbx import collect,db,store
from rbx.api import RateLimited


class Fake:
    requests = 0
    stop = None

    def games(self, ids):
        self.requests += 1
        if self.requests == self.stop:
            raise RateLimited("HTTP 429")
        return [dict(id=i, rootPlaceId=i+10000, name=str(i), playing=6000 if i<=200 else 50) for i in ids]

    def votes(self, ids):
        return {i:(2,1) for i in ids}



class BatchTest(unittest.TestCase):
    def test_resume(self):
        c = db.connect(":memory:")
        f = Fake()
        collect.upsert_games(c, f, range(1,401))
        c.execute("INSERT INTO chart_positions SELECT 'test', i, i, 1, now() FROM range(1,1001) t(i)")
        collect.upsert_games(c, f, [2000])
        f.stop = 5
        self.assertEqual(collect.small_cycle(c, f), 0)
        self.assertEqual(c.execute("select count(*) from game_snapshots").fetchone()[0], 100)
        with tempfile.TemporaryDirectory() as tmp:
            store.export(c, tmp)
            c.close()
            c = db.connect(":memory:")
            store.load(c, tmp)
        self.assertEqual(collect.small_cycle(c, f), 0)
        self.assertEqual(c.execute("select count(*) from game_snapshots").fetchone()[0], 400)
        self.assertEqual(c.execute("select count(*) from games").fetchone()[0], 501)
        self.assertEqual(c.execute("select count(*) from game_snapshots where universe_id=2000").fetchone()[0], 0)
        self.assertEqual(c.execute("select count(distinct universe_id) from game_snapshots").fetchone()[0], 350)
        c.close()

    def test_placeholder_does_not_discard_good_games(self):
        c = db.connect(":memory:")
        f = Fake()
        collect.upsert_games(c, f, [1, 2, 3])
        c.execute("INSERT INTO chart_positions SELECT 'test', i, i, 1, now() FROM range(1,4) t(i)")
        good = f.games([1, 3])
        f.games = lambda ids: [good[1], dict(id=0, rootPlaceId=0), good[0],
                               good[0], dict(id=99, rootPlaceId=199)]
        def votes(ids):
            self.assertEqual(sorted(ids), [1, 3])
            return {}
        f.votes = votes
        self.assertEqual(collect.small_cycle(c, f), 0)
        self.assertEqual(c.execute("SELECT universe_id FROM game_snapshots ORDER BY 1").fetchall(),
                         [(1,), (3,)])
        self.assertEqual(c.execute("SELECT count(*) FROM games WHERE alive").fetchone()[0], 3)
        f.games = lambda ids: [dict(id=0, rootPlaceId=0)]
        self.assertEqual(collect.small_cycle(c, f), 1)
        self.assertEqual(c.execute("SELECT count(*) FROM games WHERE alive").fetchone()[0], 3)
        c.close()
