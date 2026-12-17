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
        return [dict(id=i, name=str(i), playing=6000 if i<200 else 50) for i in ids]

    def votes(self, ids):
        return {i:(2,1) for i in ids}

    def rolimons(self):
        return dict.fromkeys(range(1000))


class BatchTest(unittest.TestCase):
    def test_resume(self):
        c = db.connect(":memory:")
        f = Fake()
        collect.upsert_games(c, f, range(400))
        f.stop = 4
        self.assertEqual(collect.small_cycle(c, f), 0)
        self.assertEqual(c.execute("select count(*) from game_snapshots").fetchone()[0], 100)
        with tempfile.TemporaryDirectory() as tmp:
            store.export(c, tmp)
            c.close()
            c = db.connect(":memory:")
            store.load(c, tmp)
        self.assertEqual(collect.small_cycle(c, f), 0)
        self.assertEqual(c.execute("select count(*) from game_snapshots").fetchone()[0], 400)
        self.assertEqual(c.execute("select count(*) from games").fetchone()[0], 500)
        self.assertEqual(c.execute("select count(distinct universe_id) from game_snapshots").fetchone()[0], 350)
        c.close()
