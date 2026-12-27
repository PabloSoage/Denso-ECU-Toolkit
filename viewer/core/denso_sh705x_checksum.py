#!/usr/bin/env python3
"""Denso SH705x (SH7055/SH7058) ROM checksum verifier & updater.

Public algorithm (Scoobypedia DBW / RomRaider / FastECU family), verified on
real stock ROMs from bludgod/RomRaider:

  Table @ 0x7FB80 (512 KiB SH7055) or 0xFFB80 (1 MiB SH7058)
  Entry: big-endian u32 start, u32 end (inclusive), u32 balance
  Invariant: sum(BE u32 words in [start..end]) + balance == 0x5AA5A55A
  Disabled slot: start=end=0, balance=0x5AA5A55A
  The table always has 17 entries (ScoobyRom, FastECU)

Diesel 1 MiB images count the word at 0xFFAFC as 0xFFFFFFFF, whatever it holds
(FastECU). The image does not say which rule it follows, so ``verify`` accepts
either and ``fix`` asks when it cannot tell.
"""
from __future__ import annotations

import argparse
import hashlib
import struct
import sys
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

MAGIC = 0x5AA5A55A
TABLE_OFF_BY_SIZE = {0x80000: 0x7FB80, 0x100000: 0xFFB80}
ENTRIES = 17
DIESEL_WORD_BY_SIZE = {0x100000: 0xFFAFC}


@dataclass
class Descriptor:
    index: int
    offset: int
    start: int
    end: int
    balance: int
    calculated_sum: int
    expected_balance: int
    valid: bool
    disabled: bool


def table_offset_for(rom: bytes) -> int:
    if len(rom) not in TABLE_OFF_BY_SIZE:
        raise ValueError(f"unsupported ROM size {len(rom)}: expected 512 KiB or 1 MiB")
    return TABLE_OFF_BY_SIZE[len(rom)]


def sum_be_u32(rom: bytes, start: int, end: int) -> int:
    if start > end or end >= len(rom) or (end + 1 - start) % 4:
        raise ValueError(f"bad range {start:#x}-{end:#x}")
    total = 0
    for off in range(start, end + 1, 4):
        total += struct.unpack_from(">I", rom, off)[0]
    return total & 0xFFFFFFFF


def _diesel_correction(rom: bytes, start: int, end: int) -> int:
    """What the diesel rule adds to the plain sum of ``start..end`` (0 if nothing)."""
    word = DIESEL_WORD_BY_SIZE.get(len(rom))
    if word is None or not start <= word <= end:
        return 0
    return (0xFFFFFFFF - struct.unpack_from(">I", rom, word)[0]) & 0xFFFFFFFF


def parse_table(rom: bytes, diesel: bool | None = None) -> list[Descriptor]:
    """Read all the entries. Raises ``ValueError`` if any does not look like one.

    ``diesel=None`` takes the diesel rule for an entry only if its stored balance
    matches that rule and not the plain one.
    """
    table_off = table_offset_for(rom)
    out: list[Descriptor] = []
    for i in range(ENTRIES):
        off = table_off + i * 12
        start, end, bal = struct.unpack_from(">III", rom, off)
        if start == 0 and end == 0 and bal == MAGIC:
            out.append(Descriptor(i, off, start, end, bal, 0, MAGIC, True, True))
            continue
        if not (start < end < len(rom)) or start % 4 or (end + 1) % 4:
            raise ValueError(f"no checksum table at {table_off:#x}: entry {i} is not a valid range")
        plain = sum_be_u32(rom, start, end)
        as_diesel = (plain + _diesel_correction(rom, start, end)) & 0xFFFFFFFF
        if diesel is None:
            s = as_diesel if bal == (MAGIC - as_diesel) & 0xFFFFFFFF else plain
        else:
            s = as_diesel if diesel else plain
        expected = (MAGIC - s) & 0xFFFFFFFF
        out.append(Descriptor(i, off, start, end, bal, s, expected, bal == expected, False))
    return out


def verify(rom: bytes, diesel: bool | None = None) -> tuple[bool, list[Descriptor], int]:
    descs = parse_table(rom, diesel)
    return all(d.valid for d in descs), descs, table_offset_for(rom)


def fix(rom: bytes, diesel: bool | None = None) -> tuple[bytes, list[Descriptor]]:
    """Rewrite the stale balances, and nothing else."""
    data = bytearray(rom)
    for d in parse_table(rom, diesel):
        if d.valid:
            continue
        if diesel is None and _diesel_correction(rom, d.start, d.end):
            raise ValueError(
                f"entry {d.index} has a different checksum on petrol and diesel ECUs: "
                "say which one this is (--diesel or --no-diesel)"
            )
        struct.pack_into(">I", data, d.offset + 8, d.expected_balance)
    ok, descs, _ = verify(bytes(data), diesel)
    if not ok:
        raise ValueError("the balances do not settle: a checked range covers the table itself")
    return bytes(data), descs


def byte_diffs(a: bytes, b: bytes) -> list[int]:
    if len(a) != len(b):
        raise ValueError("length mismatch")
    return [i for i, (x, y) in enumerate(zip(a, b, strict=True)) if x != y]


def balance_offsets(descs: list[Descriptor]) -> set[int]:
    """File offsets of the 4-byte balance fields for active descriptors."""
    out: set[int] = set()
    for d in descs:
        if d.disabled:
            continue
        out.update(range(d.offset + 8, d.offset + 12))
    return out


def result_text(descs: Iterable[Descriptor], ok: bool) -> str:
    if all(d.disabled for d in descs):
        return "ALL CHECKSUMS DISABLED"
    return "100% VALID" if ok else "STALE/INVALID"


def format_report(descs: list[Descriptor], table_off: int, ok: bool) -> str:
    lines = [
        f"table_offset=0x{table_off:06X}",
        f"magic=0x{MAGIC:08X}",
        f"result={result_text(descs, ok)}",
    ]
    for d in descs:
        if d.disabled:
            lines.append(
                f"[{d.index}] DISABLED @0x{d.offset:06X} bal=0x{d.balance:08X} "
                f"{'OK' if d.valid else 'BAD'}"
            )
        else:
            lines.append(
                f"[{d.index}] 0x{d.start:06X}-0x{d.end:06X} stored_bal=0x{d.balance:08X} "
                f"sum=0x{d.calculated_sum:08X} expect_bal=0x{d.expected_balance:08X} "
                f"{'OK' if d.valid else 'STALE'}"
            )
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p_v = sub.add_parser("verify", help="verify ROM checksums")
    p_f = sub.add_parser("fix", help="recalculate balances into new file")
    for p in (p_v, p_f):
        p.add_argument("rom", type=Path)
        p.add_argument("--diesel", action=argparse.BooleanOptionalAction, default=None,
                       help="which rule a 1 MiB image follows (default: work it out)")
    p_f.add_argument("-o", "--output", type=Path, required=True)

    args = ap.parse_args(argv)
    rom = args.rom.read_bytes()
    print(f"rom={args.rom} size={len(rom)} sha256={hashlib.sha256(rom).hexdigest()}")
    try:
        ok, descs, off = verify(rom, args.diesel)
        print(format_report(descs, off, ok))
        if args.cmd == "verify":
            return 0 if ok else 1
        fixed, descs = fix(rom, args.diesel)
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    args.output.write_bytes(fixed)
    print("AFTER:")
    print(format_report(descs, off, True))
    print(f"wrote {args.output} sha256={hashlib.sha256(fixed).hexdigest()}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
