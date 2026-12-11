#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Contract 1.5 end to end, with the fake Keyence SR-X and FloorWatch's own
service code (pcb-depaneler docs/LINUXCNC_PC_WORK.md §2.0d, package 13c):

    scan_request.json (request_id)  ->  ScanWorker triggers the fake reader
    ->  scan.received with that request_id in the agent's real spool
    ->  FloorWatch ingest + gate (in process, a temporary ledger)
    ->  the feedback, through JSON  ->  GateWriter  ->  cycle_gate.json
        with the same request_id, this machine, and the agent's machine_id.

Needs a FloorWatch checkout with contract 1.5: set FLOORWATCH_SRC to its root
(the folder holding src/floorwatch_service). Skipped otherwise. No network, no
LinuxCNC: the HTTP transport between agent and service is not in this test
(the forwarder's own tests cover it); everything either side of it is.
"""
import json
import os
import sys
import tempfile
import time
import unittest

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "tools"))

import agent_mes_gate as mg  # noqa: E402
import agent_mes_spool as ms  # noqa: E402
import agent_scan_tcp as st  # noqa: E402
from fake_srx import FakeSrx  # noqa: E402

FW = os.environ.get("FLOORWATCH_SRC", "")
FW_SRC = os.path.join(FW, "src")
HAVE_FW = bool(FW) and os.path.isfile(os.path.join(FW_SRC, "floorwatch_service", "execution.py"))
if HAVE_FW:
    sys.path.insert(0, FW_SRC)

CONTRACT = os.path.join(ROOT, "contracts", "mes", "v1")
SITE = "5f0c1d2e-8a3b-4c5d-9e6f-0a1b2c3d4e5f"
MACHINE = "8d7c6b5a-4f3e-4d2c-8b1a-0f9e8d7c6b5a"
MAC = "00:01:FC:12:34:56"
PROFILE = {"name": "pcb", "match": {"type": "regex", "pattern": r"(?P<id>[A-Z0-9-]{3,30})"},
           "entity_kind": "unit", "namespace": "pcb"}


def wait_for(cond, timeout=5.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if cond():
            return True
        time.sleep(0.02)
    return cond()


@unittest.skipUnless(HAVE_FW, "set FLOORWATCH_SRC to a FloorWatch checkout with MES contract 1.5")
class RequestIdEndToEnd(unittest.TestCase):
    def setUp(self):
        from floorwatch_service import connectors, lookup, profiles, store
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        d = self.tmp.name
        self.config_dir, self.mw_data = os.path.join(d, "agent"), os.path.join(d, "mw_data")
        os.makedirs(os.path.join(self.config_dir, "scanner"))
        os.makedirs(self.mw_data)
        # the site service: a ledger, this site, a code profile that identifies PCB-... codes
        self.conn = store.open_store(os.path.join(d, "ledger.db"))
        self.addCleanup(self.conn.close)
        self.conn.execute("UPDATE meta SET value = ? WHERE key = 'site_id'", (SITE,))
        profiles.save(self.conn, [PROFILE], "test")
        self.fw_ctx, self.breakers = connectors.context(os.path.join(d, "fw")), lookup.Breakers()
        # the agent: its real spool and scan worker, the fake reader
        self.spool = ms.Spool(os.path.join(self.config_dir, "mes_spool.db"), MACHINE, "4f1c2a9e7b3d5c60", "1.9.0")
        self.addCleanup(self.spool.close)
        self.spool.set_site_id(SITE)
        self.fake = FakeSrx(codes=["PCB-0001", "PCB-0002"], mac=MAC).start()
        self.addCleanup(self.fake.stop)
        cfg = st.ScannerConfig("A", mode="tcp", host="127.0.0.1", port=self.fake.port, mac=MAC, trigger="agent")
        self.worker = st.ScanWorker(cfg, self.spool, self.config_dir, self.mw_data, st.ContractFeatures(CONTRACT))
        self.worker.start()
        self.addCleanup(self.worker.stop)
        self.assertTrue(wait_for(lambda: self.worker.status["state"] == "connected"), self.worker.status)
        self.gate = mg.GateWriter(self.mw_data, MACHINE)

    def request(self, rid):
        doc = {"scanner": "A", "request_id": rid, "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
               "timeout_ms": 2000}
        tmp = os.path.join(self.mw_data, "scan_request.json.tmp")
        with open(tmp, "w") as f:
            json.dump(doc, f)
        os.replace(tmp, os.path.join(self.mw_data, "scan_request.json"))

    def forward(self):
        """The forwarder's part: every pending event to the service, then one feedback poll."""
        from floorwatch_service import execution, feedback, ingest, profiles
        rows = self.spool.pending()
        events = [json.loads(body) for _seq, body in rows]
        got = ingest.ingest(self.conn, ingest.Caller(machine_id=MACHINE, site_id=SITE), events)
        self.assertEqual([r.status for r in got], ["stored"] * len(events), got)
        self.spool.mark_acked([seq for seq, _b in rows])
        profiles.resolve_pending(self.conn, self.fw_ctx, self.breakers)
        execution.set_gate_policy(self.conn, "enforce", "test")
        fb = json.loads(json.dumps(feedback.feedback(self.conn, MACHINE)))   # as it crosses HTTP
        self.assertTrue(self.gate(fb, int(time.time() * 1000)))
        with open(os.path.join(self.mw_data, "cycle_gate.json"), encoding="utf-8") as f:
            return json.load(f), events

    def scanned(self, rid):
        n = len(self.spool.pending(types=["scan.received"]))
        self.request(rid)
        self.assertTrue(wait_for(lambda: len(self.spool.pending(types=["scan.received"])) > n))
        scan = json.loads(self.spool.pending(types=["scan.received"])[-1][1])
        self.assertEqual(scan["payload"]["request_id"], rid)
        return scan["correlation"]["scan_id"]

    def bind(self, scan_id):
        """binding.requested as the agent's local UI (or the fleet simulator) sends it."""
        self.spool.add("binding.requested", {"scan_ids": [scan_id], "fixture_positions": {}, "reason": "next panel"},
                       time.time())

    def test_request_id_reaches_cycle_gate_json(self):
        rid = "3f2a9c0d6b7e4f1a8c5d2e9b0a7f6c31"      # DePanel's execution id (32 hex)
        sid = self.scanned(rid)
        doc, events = self.forward()                  # scanned, not bound yet: not tied to the request
        self.assertEqual([e["payload"].get("request_id") for e in events if e["type"] == "scan.received"], [rid])
        self.assertEqual((doc["cycle_gate"]["machine"], doc["machine_id"]), (MACHINE, MACHINE))
        self.assertNotIn("request_id", doc["cycle_gate"])
        self.bind(sid)
        doc, _ = self.forward()
        self.assertEqual(doc["schema"], "lcnc-agent.cycle_gate/1")
        self.assertEqual(doc["cycle_gate"]["request_id"], rid)
        self.assertEqual(doc["cycle_gate"]["machine"], MACHINE)
        self.assertEqual(doc["machine_id"], MACHINE)
        self.assertEqual(doc["cycle_gate"]["policy"], "enforce")
        self.assertIn("no_order", doc["cycle_gate"]["reasons"])     # no work order in this ledger

    def test_the_next_panel_replaces_the_request(self):
        first = self.scanned("req-panel-1")
        self.bind(first)
        self.assertEqual(self.forward()[0]["cycle_gate"]["request_id"], "req-panel-1")
        second = self.scanned("req-panel-2")
        doc, _ = self.forward()                       # newest scan not bound yet: no request named
        self.assertNotIn("request_id", doc["cycle_gate"])
        self.bind(second)                             # replaces the first (no positions)
        self.assertEqual(self.forward()[0]["cycle_gate"]["request_id"], "req-panel-2")


if __name__ == "__main__":
    unittest.main()
