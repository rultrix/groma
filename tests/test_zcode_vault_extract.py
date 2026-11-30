"""ZCode message rows → vault records: mapping, cursor and replay behaviour.

Rows are built in memory in exactly the shape `lab.zcode_db.message_rows`
returns (raw JSON strings for `data`, parts attached), so the mapper is tested
against the reader's contract without a database.
"""

from __future__ import annotations

import hashlib
import json
import tempfile
import unittest
from pathlib import Path

import statebox  # noqa: F401  -- must land before any lab import touches state

from lab.vault import (
    LabError,
    _zcode_row_bytes,
    extract_zcode_session,
    zcode_records,
)

DAY1_MS = 1794829652584   # 2026-11-16T11:47:32.584Z
DAY2_MS = 1794916000000   # 2026-11-17T11:46:40Z (next UTC day)
KEY = "zcode:11111111-1111-4111-8111-111111111111"


def part(pid, mid, tc, data):
    return {"id": pid, "message_id": mid, "time_created": tc,
            "time_updated": tc, "data": json.dumps(data, ensure_ascii=False)}


def row(rid, tc, data, parts=()):
    return {"id": rid, "session_id": "sess_x", "time_created": tc, "time_updated": tc,
            "data": json.dumps(data, ensure_ascii=False), "sequence": None, "parts": list(parts)}


def text_row(rid, tc, text, role="user"):
    return row(rid, tc, {"role": role},
               [part(rid + "-p1", rid, tc, {"type": "text", "text": text})])


class Mapping(unittest.TestCase):
    def test_a_text_part_becomes_a_message_record(self) -> None:
        records, stats = zcode_records([text_row("m1", DAY1_MS, "问")], KEY)
        self.assertEqual(stats["records"], 1)
        record = records[0]
        self.assertEqual(record["type"], "message")
        self.assertEqual(record["role"], "user")
        self.assertEqual(record["text"], "问")
        self.assertIsNone(record["reasoning"])
        self.assertIsNone(record["tool"])

    def test_marked_injections_are_stored_never_while_unmarked_text_stays(self) -> None:
        # The environment block is harness-injected but carries no structural
        # marker, so it stays — the same treatment claude-family gives unwrapped
        # content. Only `synthetic` / `runtimeMessage` blocks are dropped.
        mixed = row("m1", DAY1_MS, {"role": "user"}, [
            part("p-env", "m1", DAY1_MS, {"type": "text", "text": "# Environment\nstuff"}),
            part("p-syn", "m1", DAY1_MS, {"type": "text", "text": "Today is X.", "synthetic": True}),
            part("p-run", "m1", DAY1_MS,
                 {"type": "text", "text": "skills...", "metadata": {"runtimeMessage": {"source": "model"}}}),
            part("p-real", "m1", DAY1_MS, {"type": "text", "text": "真问题"}),
        ])
        records, stats = zcode_records([mixed], KEY)
        self.assertEqual(records[0]["text"], "# Environment\nstuff\n真问题")
        self.assertEqual(stats["skipped_runtime"], 2)
        only_runtime = row("m2", DAY1_MS, {"role": "user"},
                           [part("p2", "m2", DAY1_MS, {"type": "text", "text": "date", "synthetic": True})])
        records, stats = zcode_records([only_runtime], KEY)
        self.assertEqual(records, [])
        self.assertEqual(stats["empty"], 1)

    def test_a_reasoning_part_lands_in_the_reasoning_field(self) -> None:
        think = row("m1", DAY1_MS, {"role": "assistant"}, [
            part("p1", "m1", DAY1_MS, {"type": "reasoning", "text": "先看仓规"}),
            part("p2", "m1", DAY1_MS, {"type": "text", "text": "好"}),
        ])
        records, _ = zcode_records([think], KEY)
        self.assertEqual(records[0]["reasoning"], "先看仓规")
        self.assertEqual(records[0]["text"], "好")
        self.assertIs(records[0]["reasoning_encrypted"], False)

    def test_a_tool_part_keeps_the_call_input_and_output_together(self) -> None:
        tool = row("m1", DAY1_MS, {"role": "assistant"}, [
            part("p1", "m1", DAY1_MS, {
                "type": "tool", "callID": "call_9", "tool": "Read",
                "state": {"status": "completed", "input": {"file_path": "a.md"},
                          "output": "contents"},
            }),
        ])
        records, _ = zcode_records([tool], KEY)
        self.assertEqual(records[0]["type"], "tool")
        payload = records[0]["tool"][0]
        self.assertEqual(payload["call_id"], "call_9")
        self.assertEqual(payload["name"], "Read")
        self.assertEqual(payload["input"], {"file_path": "a.md"})
        self.assertEqual(payload["result"], "contents")

    def test_ui_marks_are_counted_never_stored(self) -> None:
        marks = row("m1", DAY1_MS, {"role": "assistant"}, [
            part("p1", "m1", DAY1_MS, {"type": "step-start"}),
            part("p2", "m1", DAY1_MS, {"type": "step-finish", "tokens": {}}),
            part("p3", "m1", DAY1_MS, {"type": "timeline", "timelineType": "model_change"}),
        ])
        records, stats = zcode_records([marks], KEY)
        self.assertEqual(records, [])
        self.assertEqual(stats["empty"], 1)
        self.assertEqual(stats["skipped_part"], {"step-start": 1, "step-finish": 1, "timeline": 1})

    def test_normalized_strips_wrappers_and_verbatim_keeps_them(self) -> None:
        wrapped = text_row("m1", DAY1_MS,
                           "<system-reminder>环境</system-reminder>真问题")
        cleaned, _ = zcode_records([wrapped], KEY, mode="normalized")
        self.assertEqual(cleaned[0]["text"], "真问题")
        self.assertEqual(cleaned[0]["strip"], ["system-reminder"])
        raw, _ = zcode_records([wrapped], KEY, mode="verbatim")
        self.assertIn("<system-reminder>", raw[0]["text"])
        self.assertEqual(raw[0]["strip"], [])

    def test_the_record_points_at_the_stream_and_fingerprints_the_row(self) -> None:
        target = text_row("m1", DAY1_MS, "问")
        records, _ = zcode_records([target], KEY)
        source = records[0]["source"]
        self.assertEqual(source["path"], "db.sqlite#message")
        self.assertEqual(source["row_id"], "m1")
        self.assertEqual(source["line_no"], 1)
        self.assertEqual(records[0]["ts_utc"], "2026-11-16T11:47:32.584Z")
        self.assertEqual(records[0]["granularity"], "event")
        self.assertEqual(records[0]["session_key"], KEY)
        self.assertEqual(source["bytes"], len(_zcode_row_bytes(target)))
        self.assertEqual(source["source_sha256"],
                         hashlib.sha256(_zcode_row_bytes(target)).hexdigest())

    def test_a_tampered_part_changes_the_fingerprint(self) -> None:
        original = text_row("m1", DAY1_MS, "问")
        tampered = text_row("m1", DAY1_MS, "问")
        tampered["parts"][0]["data"] = json.dumps(
            {"type": "text", "text": "问", "edited": True})
        first, _ = zcode_records([original], KEY)
        second, _ = zcode_records([tampered], KEY)
        self.assertNotEqual(first[0]["source"]["source_sha256"],
                            second[0]["source"]["source_sha256"])

    def test_an_unknown_mode_is_refused(self) -> None:
        with self.assertRaises(LabError):
            zcode_records([text_row("m1", DAY1_MS, "问")], KEY, mode="redacted")


class Extraction(unittest.TestCase):
    def setUp(self) -> None:
        self._dir = tempfile.TemporaryDirectory()
        self.vault = Path(self._dir.name).resolve() / "vault"
        self.vault.mkdir()
        self.addCleanup(self._dir.cleanup)

    def extract(self, rows, **kwargs):
        return extract_zcode_session(self.vault, KEY, rows, **kwargs)

    def test_one_shard_per_utc_day(self) -> None:
        rows = [text_row("m1", DAY1_MS, "今天"), text_row("m2", DAY2_MS, "跨天")]
        result = self.extract(rows)
        self.assertEqual(result["written"], 2)
        self.assertEqual([s["name"] for s in result["shards"]],
                         ["s000001_20261116.ndjson", "s000002_20261117.ndjson"])

    def test_a_replay_of_the_same_rows_writes_nothing(self) -> None:
        rows = [text_row("m1", DAY1_MS, "问"), text_row("m2", DAY2_MS, "答")]
        first = self.extract(rows)
        self.assertEqual(first["written"], 2)
        replay = self.extract(rows)
        self.assertEqual(replay["written"], 0)
        self.assertEqual(replay["duplicates"], 2)
        self.assertEqual(replay["shards"], [])

    def test_new_rows_continue_from_the_cursor(self) -> None:
        rows = [text_row("m1", DAY1_MS, "问")]
        self.extract(rows)
        grown = rows + [text_row("m2", DAY2_MS, "答")]
        second = self.extract(grown)
        self.assertEqual(second["written"], 1)
        self.assertEqual(second["duplicates"], 1)
        self.assertEqual([s["name"] for s in second["shards"]], ["s000002_20261117.ndjson"])

    def test_empty_rows_are_skipped_and_do_not_block_later_ones(self) -> None:
        rows = [row("m1", DAY1_MS, {"role": "user"}),  # no parts at all
                text_row("m2", DAY1_MS, "真话")]
        result = self.extract(rows)
        self.assertEqual(result["written"], 1)
        replay = self.extract(rows)
        self.assertEqual(replay["written"], 0)
        # Only the row that produced a record advances the cursor; the empty row
        # neither writes nor hides the rows after it.
        self.assertEqual(replay["duplicates"], 1)


if __name__ == "__main__":
    unittest.main()
