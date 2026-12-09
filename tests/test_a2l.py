"""Importing an ASAP2 file: maps tagged by their cells, values as blocks."""

from viewer.core import a2l
from viewer.core.data_manager import DataManager

A2L = r'''ASAP2_VERSION 1 51
/begin PROJECT P "" /begin MODULE M ""
  /begin RECORD_LAYOUT RL_u16 FNC_VALUES 1 UWORD COLUMN_DIR DIRECT /end RECORD_LAYOUT
  /begin RECORD_LAYOUT RL_f FNC_VALUES 1 FLOAT32_IEEE COLUMN_DIR DIRECT /end RECORD_LAYOUT
  /* /begin CHARACTERISTIC Hidden "" VALUE 0x1 RL_u16 0 CM 0 1 /end CHARACTERISTIC */
  /begin CHARACTERISTIC Rail_Map "rail ""asked""" MAP 0x0C2B4C RL_f 0 CM 0 100
    /begin AXIS_DESCR STD_AXIS NO_INPUT_QUANTITY CM 8 0 100 /end AXIS_DESCR
    /begin AXIS_DESCR STD_AXIS NO_INPUT_QUANTITY CM 6 0 100 /end AXIS_DESCR
  /end CHARACTERISTIC
  /begin CHARACTERISTIC DTC_P0400_TBL_A "" VALUE 0x12465C RL_u16 0 CM 0 65535 /end CHARACTERISTIC
  /begin MEASUREMENT v_rpm "" FLOAT32_IEEE CM 0 0 0 8000 ECU_ADDRESS 0xFFFEB7E4 /end MEASUREMENT
  /begin GROUP Rail "" /begin REF_CHARACTERISTIC Rail_Map /end REF_CHARACTERISTIC /end GROUP
/end MODULE /end PROJECT'''


def test_parse_reads_characteristics_layouts_and_groups():
    p = a2l.parse(A2L)
    assert p.project == "P" and p.measurements == 1
    by = {c.name: c for c in p.characteristics}
    assert set(by) == {"Rail_Map", "DTC_P0400_TBL_A"}, "the commented block is not read"
    m = by["Rail_Map"]
    assert (m.kind, m.address, m.points, m.length, m.fmt) == ("MAP", 0x0C2B4C, [8, 6], 8 * 6 * 4, ">f")
    assert m.description == 'rail "asked"' and m.groups == ["Rail"]
    assert (by["DTC_P0400_TBL_A"].length, by["DTC_P0400_TBL_A"].fmt) == (2, ">H")


def test_import_tags_maps_by_cells_and_adds_values_as_blocks(tmp_path):
    f = tmp_path / "x.a2l"
    f.write_text(A2L, encoding="utf-8")
    dm = DataManager()
    maps, blocks, meas, project = dm.import_a2l(str(f))
    assert (maps, blocks, meas, project) == (1, 1, 1, "P")
    assert dm.tags["000C2B4C"]["tags"] == ["Rail_Map", "grp:Rail"]
    assert dm.hexdump_tags["0012465C"] == {"tags": ["DTC_P0400_TBL_A"], "length": 2}
    assert dm.custom_map_settings["0012465C"]["z_format"] == ">H"
    # importing again adds nothing twice
    dm.import_a2l(str(f))
    assert dm.tags["000C2B4C"]["tags"] == ["Rail_Map", "grp:Rail"]
