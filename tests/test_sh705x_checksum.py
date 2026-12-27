"""SH7055/SH7058 checksum table, on made-up images."""

import struct

import pytest

from viewer.core import integrity
from viewer.core.denso_sh705x_checksum import (
    ENTRIES,
    MAGIC,
    TABLE_OFF_BY_SIZE,
    balance_offsets,
    byte_diffs,
    fix,
    main,
    sum_be_u32,
    verify,
)

SIZES = sorted(TABLE_OFF_BY_SIZE)
DIESEL_WORD = 0xFFAFC


def image(size, ranges):
    data = bytearray(i * 7 & 0xFF for i in range(size))
    for i in range(ENTRIES):
        entry = (0, 0, MAGIC)
        if i < len(ranges):
            start, end = ranges[i]
            entry = (start, end, (MAGIC - sum_be_u32(data, start, end)) & 0xFFFFFFFF)
        struct.pack_into(">III", data, TABLE_OFF_BY_SIZE[size] + i * 12, *entry)
    return data


def blocks(count):
    return [(0x2000 + i * 0x1000, 0x2FFF + i * 0x1000) for i in range(count)]


@pytest.mark.parametrize("size", SIZES)
@pytest.mark.parametrize("count", [1, ENTRIES])
def test_an_edit_in_the_last_range_is_seen_and_only_balances_change(size, count):
    rom = image(size, blocks(count))
    assert verify(bytes(rom))[0]
    rom[blocks(count)[-1][0] + 5] ^= 0xFF
    edited = bytes(rom)
    assert not verify(edited)[0]
    fixed, descs = fix(edited)
    assert verify(fixed)[0]
    assert set(byte_diffs(edited, fixed)) <= balance_offsets(descs)
    assert fix(fixed)[0] == fixed


@pytest.mark.parametrize("size", SIZES)
@pytest.mark.parametrize("fill", [b"\x00", b"\xff", b"\x12"])
def test_an_image_without_the_table_is_refused(size, fill):
    rom = fill * size
    with pytest.raises(ValueError):
        fix(rom)
    assert integrity.sh705x_checksum_status(rom) is None


def test_other_sizes_are_not_this_family():
    assert integrity.sh705x_checksum_status(bytes(0x180000)) is None
    with pytest.raises(ValueError):
        integrity.fix_sh705x_checksums(bytes(0x180000))


def test_all_disabled_is_not_reported_as_valid():
    assert "ALL CHECKSUMS DISABLED" in integrity.sh705x_checksum_status(bytes(image(0x80000, [])))["report"]


def test_diesel_word():
    rom = image(0x100000, [(0x2000, 0xFFAFF)])
    word = struct.unpack_from(">I", rom, DIESEL_WORD)[0]
    balance = TABLE_OFF_BY_SIZE[0x100000] + 8
    plain = struct.unpack_from(">I", rom, balance)[0]
    diesel = (plain + word - 0xFFFFFFFF) & 0xFFFFFFFF
    struct.pack_into(">I", rom, balance, diesel)
    stock = bytes(rom)
    assert verify(stock)[0]
    assert fix(stock)[0] == stock

    rom[0x3000] ^= 0xFF
    edited = bytes(rom)
    with pytest.raises(ValueError, match="diesel"):
        fix(edited)
    for rule in (True, False):
        assert verify(fix(edited, rule)[0], rule)[0]
    assert fix(edited, True)[0] != fix(edited, False)[0]


def test_command_line(tmp_path):
    rom = image(0x80000, blocks(2))
    rom[0x2005] ^= 0xFF
    source, out = tmp_path / "in.bin", tmp_path / "out.bin"
    source.write_bytes(rom)
    assert main(["verify", str(source)]) == 1
    assert main(["fix", str(source), "-o", str(out)]) == 0
    assert main(["verify", str(out)]) == 0
    source.write_bytes(bytes(0x80000))
    out.unlink()
    assert main(["fix", str(source), "-o", str(out)]) == 2
    assert not out.exists()
