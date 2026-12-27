#!/usr/bin/env python3
"""Denso SH705x (SH7055/SH7058) ROM checksum verifier & updater.

Public algorithm (Scoobypedia DBW / RomRaider / FastECU family), verified on
real stock ROMs from bludgod/RomRaider:

  Table @ 0x7FB80 (512 KiB SH7055) or 0xFFB80 (1 MiB SH7058)
  Entry: big-endian u32 start, u32 end (inclusive), u32 balance
  Invariant: sum(BE u32 words in [start..end]) + balance == 0x5AA5A55A
  Disabled slot: start=end=0, balance=0x5AA5A55A

Also usable as an importable helper for PabloSoage/Denso-ECU-Toolkit.
"""
from __future__ import annotations

import argparse
import hashlib
import struct
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, Optional

MAGIC = 0x5AA5A55A
TABLE_OFF_BY_SIZE = {0x80000: 0x7FB80, 0x100000: 0xFFB80}
MAX_ENTRIES = 16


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
    if len(rom) in TABLE_OFF_BY_SIZE:
        return TABLE_OFF_BY_SIZE[len(rom)]
    # Fall back: scan for a plausible first active entry near known slots
    for off in (0x7FB80, 0xFFB80):
        if off + 12 <= len(rom):
            start, end, bal = struct.unpack_from(">III", rom, off)
            if start == 0 and end == 0 and bal == MAGIC:
                return off
            if 0 < start < end < len(rom) and (end + 1 - start) % 4 == 0:
                return off
    raise ValueError(f"unsupported ROM size {len(rom)} — expected 512KiB or 1MiB SH705x")


def sum_be_u32(rom: bytes, start: int, end: int) -> int:
    if start > end or end >= len(rom) or (end + 1 - start) % 4:
        raise ValueError(f"bad range {start:#x}-{end:#x}")
    total = 0
    for off in range(start, end + 1, 4):
        total += struct.unpack_from(">I", rom, off)[0]
    return total & 0xFFFFFFFF


def parse_table(rom: bytes, table_off: Optional[int] = None) -> list[Descriptor]:
    table_off = table_off if table_off is not None else table_offset_for(rom)
    out: list[Descriptor] = []
    for i in range(MAX_ENTRIES):
        off = table_off + i * 12
        if off + 12 > len(rom):
            break
        start, end, bal = struct.unpack_from(">III", rom, off)
        if start == 0 and end == 0:
            out.append(
                Descriptor(
                    i, off, start, end, bal, 0, MAGIC, bal == MAGIC, True
                )
            )
            continue
        if not (0 <= start <= end < len(rom)) or (end + 1 - start) % 4:
            # Stop at first garbage after disabled run
            break
        s = sum_be_u32(rom, start, end)
        expected = (MAGIC - s) & 0xFFFFFFFF
        out.append(
            Descriptor(
                i, off, start, end, bal, s, expected, bal == expected, False
            )
        )
    return out


def verify(rom: bytes) -> tuple[bool, list[Descriptor], int]:
    table_off = table_offset_for(rom)
    descs = parse_table(rom, table_off)
    ok = bool(descs) and all(d.valid for d in descs)
    return ok, descs, table_off


def fix(rom: bytes) -> tuple[bytes, list[Descriptor]]:
    data = bytearray(rom)
    table_off = table_offset_for(data)
    descs = parse_table(bytes(data), table_off)
    for d in descs:
        if d.disabled:
            # Keep sentinel shape; do not invent new slots.
            if d.balance != MAGIC or d.start != 0 or d.end != 0:
                struct.pack_into(">III", data, d.offset, 0, 0, MAGIC)
            continue
        if d.balance != d.expected_balance:
            struct.pack_into(">I", data, d.offset + 8, d.expected_balance)
    ok, descs2, _ = verify(bytes(data))
    if not ok:
        raise RuntimeError("internal fix failed to reach 100% VALID")
    return bytes(data), descs2


def byte_diffs(a: bytes, b: bytes) -> list[int]:
    if len(a) != len(b):
        raise ValueError("length mismatch")
    return [i for i, (x, y) in enumerate(zip(a, b)) if x != y]


def balance_offsets(descs: list[Descriptor]) -> set[int]:
    """File offsets of the 4-byte balance fields for active descriptors."""
    out: set[int] = set()
    for d in descs:
        if d.disabled:
            continue
        out.update(range(d.offset + 8, d.offset + 12))
    return out


def find_magic_and_table_xrefs(rom: bytes, table_off: Optional[int] = None) -> dict:
    """Prove the ROM actually embeds MAGIC and the checksum table pointer.

    Uses literal-pool scanning plus Capstone SH-2 (big-endian) disassembly of
    code windows that reference those immediates / PC-relative loads.
    """
    table_off = table_off if table_off is not None else table_offset_for(rom)
    magic_be = struct.pack(">I", MAGIC)
    table_be = struct.pack(">I", table_off)

    magic_hits = []
    start = 0
    while True:
        i = rom.find(magic_be, start)
        if i < 0:
            break
        magic_hits.append(i)
        start = i + 1

    table_hits = []
    start = 0
    while True:
        i = rom.find(table_be, start)
        if i < 0:
            break
        # skip the table itself / nearby descriptor words
        if abs(i - table_off) > 64:
            table_hits.append(i)
        start = i + 1

    disasm_hits = []
    try:
        from capstone import Cs, CS_ARCH_SH, CS_MODE_SH2, CS_MODE_BIG_ENDIAN

        md = Cs(CS_ARCH_SH, CS_MODE_SH2 + CS_MODE_BIG_ENDIAN)
        md.detail = False
        # Scan early code + a band before the table (common for verify routines).
        windows = [(0x1000, min(0x20000, len(rom)))]
        if table_off > 0x8000:
            windows.append((max(0, table_off - 0x8000), table_off))
        for lo, hi in windows:
            chunk = rom[lo:hi]
            for insn in md.disasm(chunk, lo):
                text = f"{insn.mnemonic} {insn.op_str}".lower()
                if "5aa5" in text or "a55a" in text or f"{table_off:x}" in text:
                    disasm_hits.append(
                        {
                            "addr": insn.address,
                            "bytes": insn.bytes.hex(),
                            "text": f"{insn.mnemonic} {insn.op_str}",
                        }
                    )
    except Exception as exc:  # pragma: no cover - environment dependent
        disasm_hits = [{"error": str(exc)}]

    return {
        "table_offset": table_off,
        "magic_literal_offsets": magic_hits,
        "table_ptr_literal_offsets": table_hits,
        "capstone_hits": disasm_hits[:20],
        "ok": bool(magic_hits) and (bool(table_hits) or table_off in (0x7FB80, 0xFFB80)),
    }


def format_report(descs: Iterable[Descriptor], table_off: int, ok: bool) -> str:
    lines = [
        f"table_offset=0x{table_off:06X}",
        f"magic=0x{MAGIC:08X}",
        f"result={'100% VALID' if ok else 'STALE/INVALID'}",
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


def main(argv: Optional[list[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    sub = ap.add_subparsers(dest="cmd", required=True)

    p_v = sub.add_parser("verify", aliases=["--verify"], help="verify ROM checksums")
    # also support --verify as flag style via optional
    p_v.add_argument("rom", type=Path)

    p_f = sub.add_parser("fix", help="recalculate balances into new file")
    p_f.add_argument("rom", type=Path)
    p_f.add_argument("-o", "--output", type=Path, required=True)

    # dual CLI: python denso_sh705x_checksum.py --verify file.bin
    # handled below if first arg is --verify/--fix
    if argv is None:
        argv = sys.argv[1:]
    if argv and argv[0] in ("--verify", "--fix"):
        mode = argv[0][2:]
        if mode == "verify":
            argv = ["verify", *argv[1:]]
        else:
            # --fix in.bin -o out.bin
            argv = ["fix", *argv[1:]]

    args = ap.parse_args(argv)
    rom = args.rom.read_bytes()
    print(f"rom={args.rom} size={len(rom)} sha256={hashlib.sha256(rom).hexdigest()}")

    if args.cmd == "verify":
        ok, descs, off = verify(rom)
        print(format_report(descs, off, ok))
        return 0 if ok else 1

    if args.cmd == "fix":
        ok0, descs0, off = verify(rom)
        print("BEFORE:")
        print(format_report(descs0, off, ok0))
        fixed, descs1 = fix(rom)
        args.output.write_bytes(fixed)
        print("AFTER:")
        print(format_report(descs1, off, True))
        print(f"wrote {args.output} sha256={hashlib.sha256(fixed).hexdigest()}")
        return 0

    return 2


if __name__ == "__main__":
    raise SystemExit(main())
