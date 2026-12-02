import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
import grokbot as cli
import grokbot_sessions as sessions
import grokbot_where as where

BOT = "f44b012d-e4ad-498f-bf2b-5365a6c25d86"
MAC = {"machineId": "mac", "label": "test.local", "connected": True, "localToolPermission": "always"}


class Gateway:
    def __init__(self, machines):
        self.list = machines

    def machines(self):
        return self.list


class Conversation:
    def __init__(self, mode, machine, session=None):
        self.where, self.machine, self.session = mode, machine, session


class WhereCycleTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        env = patch.dict(os.environ, AGENT_PICKER_STATE_HOME=str(Path(temp.name) / "state"))
        env.start()
        self.addCleanup(env.stop)
        mine = patch.object(cli, "this_mac", return_value=True)
        mine.start()
        self.addCleanup(mine.stop)
        desktops = patch.object(cli, "desktops", side_effect=lambda machines: machines)
        desktops.start()
        self.addCleanup(desktops.stop)

    def test_a_new_conversation_cycles_local_cloud_any(self):
        c, gateway = Conversation(where.LOCAL, MAC), Gateway([MAC])
        self.assertTrue(cli.cycle_where(c, gateway).startswith("Cloud"))
        self.assertEqual((c.where, c.machine), (where.CLOUD, None))
        self.assertTrue(cli.cycle_where(c, gateway).startswith("Any"))
        self.assertEqual((c.where, c.machine), (where.AUTO, MAC))
        self.assertTrue(cli.cycle_where(c, gateway).startswith("Local"))
        self.assertEqual(c.where, where.LOCAL)

    def test_a_saved_local_conversation_skips_the_cloud_and_saves_its_mode(self):
        session = {"id": BOT, "cwd": "/tmp", "machine": "mac", "where": where.LOCAL, "messages": [], "pending": None}
        c = Conversation(where.LOCAL, MAC, session)
        self.assertTrue(cli.cycle_where(c, Gateway([MAC])).startswith("Any"))
        self.assertEqual(sessions.load(BOT)["where"], where.AUTO)
        self.assertTrue(cli.cycle_where(c, Gateway([MAC])).startswith("Local"))

    def test_a_saved_cloud_conversation_stays_put(self):
        c = Conversation(where.CLOUD, None, {"id": BOT, "cwd": "/tmp", "machine": None, "where": where.CLOUD})
        self.assertIn("stays on the cloud computer", cli.cycle_where(c, Gateway([MAC])))
        self.assertEqual(c.where, where.CLOUD)

    def test_an_offline_mac_is_skipped_without_waiting_for_the_app(self):
        c = Conversation(where.CLOUD, None)
        offline = Gateway([dict(MAC, connected=False)])
        with patch.object(cli, "connect_machine", side_effect=AssertionError("must not open the app")):
            self.assertIn("not connected", cli.cycle_where(c, offline))
        self.assertEqual((c.where, c.machine), (where.CLOUD, None))


if __name__ == "__main__":
    unittest.main()
