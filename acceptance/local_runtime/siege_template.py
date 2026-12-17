"""Read-only template inventory for the supported four-player protocol capture.

The initialisation layout is defined in LocalArknights Op300.java at
7bb8769dab9ea6c77e71b4dc6b2a13d0dd5afb62. Profiles, free-form names, player
identifiers and raw board bytes are never returned. This inspection grants no
evidence of world entry, player control, round changes or game results.
"""
from hashlib import sha256
import re


def require(condition, code):
    if not condition:
        raise ValueError(code)


class Reader:
    def __init__(self, payload):
        require(type(payload) is bytes and len(payload) <= 2**20, "invalid_initialization")
        self.data = memoryview(payload)
        self.position = 0

    def take(self, size):
        end = self.position + size
        require(end <= len(self.data), "incomplete_initialization")
        part = self.data[self.position:end]
        self.position = end
        return part

    def byte(self):
        return self.take(1)[0]

    def count(self):
        return int.from_bytes(self.take(2), "big")

    def field(self):
        return self.take(self.count())

    def skip_strings(self, count):
        for _ in range(count):
            self.field()

    def skip_profile(self):
        self.skip_strings(7)
        self.take(5)
        self.field()
        self.take(1)
        self.field()
        for _ in range(self.count()):
            self.field()
            self.take(2 * self.count())

    def character(self):
        self.field()
        actor = bytes(self.field())
        self.skip_strings(4)
        self.take(4)
        self.skip_strings(self.byte())
        self.take(1)
        if re.fullmatch(rb"char_[0-9]{1,8}_[A-Za-z0-9_]{1,64}", actor):
            return actor.decode("ascii")
        return None


def inventory(payload):
    reader = Reader(payload)
    reader.skip_strings(4)
    reader.take(6)
    bands = reader.byte()
    reader.skip_strings(bands)
    require(reader.count() == 4, "expected_four_players")
    seats = []
    for index in range(4):
        reader.field()
        reader.take(1)
        count = reader.count()
        actors = [reader.character() for _ in range(count)]
        seats.append(dict(
            seat=index + 1, entries=count, unrecognised=actors.count(None),
            characters=[actor for actor in actors if actor is not None]
        ))
        reader.skip_profile()
    initial = reader.take(len(payload) - reader.position)
    require(len(initial) > 0, "no_initial_snapshot")
    return dict(
        seats=seats,
        bands=bands,
        initial_bytes=len(initial),
        initial_sha256=sha256(initial).hexdigest(),
        initial_semantics="opaque",
        world_played=False,
    )


def describe(data, expected_sha, timings):
    """Recheck the supplied pair before counting a single template's initial snapshot."""
    from . import inspect_siege_replay as framing

    require(type(timings) is bytes, "timing_raw_bytes_required")
    report = framing.inspect(data, expected_sha, timings)
    records = framing.decode(data)
    initial = [(idx, start, size) for idx, (start, op, size) in enumerate(records, 1) if op == 300]
    require(len(initial) == 1, "one_four_player_template_required")
    seq, start, size = initial[0]
    model = inventory(data[start + 8:start + 8 + size])
    steps = [i for i, (_, op, _) in enumerate(records, 1) if op == 302]
    require(steps and seq < steps[0], "missing_step_after_initialization")
    gap = [op for _, op, _ in records[seq:steps[0] - 1] if op not in framing.FILTERED]
    seats = model["seats"]
    return dict(
        schema="arkdps.siege-template/1", recording_sha256=report["recording_sha256"],
        timings_sha256=sha256(timings).hexdigest(), records=len(records), four_player=True,
        entries_by_seat=[seat["entries"] for seat in seats],
        unrecognised_entries=sum(seat["unrecognised"] for seat in seats),
        distinct_characters=len({c for seat in seats for c in seat["characters"]}),
        band_count=model["bands"],
        initial_snapshot_bytes=model["initial_bytes"], initial_snapshot_sha256=model["initial_sha256"],
        initialization_ordinal=seq, first_step_ordinal=steps[0],
        retained_messages_between=len(gap), board_status_between=gap.count(310),
        initial_semantics="opaque", world_played=False, combat_rounds_verified=0,
        go_configurations=[],
    )


def main():
    import argparse
    import json
    from pathlib import Path
    from .inspect_siege_replay import MAX_BYTES

    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--recording", type=Path, required=True)
    cli.add_argument("--timings", type=Path, required=True)
    cli.add_argument("--sha256", required=True)
    args = cli.parse_args()
    require(all(0 < name.stat().st_size <= MAX_BYTES for name in (args.recording, args.timings)),
            "oversize_or_empty_pair")
    evidence = describe(args.recording.read_bytes(), args.sha256, args.timings.read_bytes())
    print(json.dumps(evidence, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
