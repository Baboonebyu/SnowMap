"""Build a small browser-ready state boundary file from the Census states shapefile."""

import json
import struct
import sys
import zipfile
from pathlib import Path

from extract_snodas_utah import read_shapefile_polygon


def state_records(data: bytes) -> list[str]:
    count = struct.unpack_from("<I", data, 4)[0]
    header_length, record_length = struct.unpack_from("<HH", data, 8)
    fields = []
    offset = 32
    while offset < header_length and data[offset] != 0x0D:
        field = data[offset:offset + 32]
        fields.append((field[:11].split(b"\0", 1)[0].decode("ascii").strip(), field[16]))
        offset += 32
    names = [name for name, _ in fields]
    code_index = names.index("STATEFP")
    code_offset = 1 + sum(length for _, length in fields[:code_index])
    width = fields[code_index][1]
    result = []
    for i in range(count):
        start = header_length + i * record_length
        result.append(data[start + code_offset:start + code_offset + width].decode("ascii").strip())
    return result


def main() -> None:
    source = Path(sys.argv[1] if len(sys.argv) > 1 else "data/raw/cb_2025_us_state_500k.zip")
    output = Path(sys.argv[2] if len(sys.argv) > 2 else "web/state-boundaries.js")
    utah_svg = output.with_name("utah-outline.svg")
    with zipfile.ZipFile(source) as archive:
        shp = next(name for name in archive.namelist() if name.lower().endswith(".shp"))
        dbf = next(name for name in archive.namelist() if name.lower().endswith(".dbf"))
        codes = state_records(archive.read(dbf))
        shape_data = archive.read(shp)

    states = []
    utah_path_data = ""
    for index, code in enumerate(codes):
        # Utah and the six neighboring states provide geographic context.
        if code not in {"49", "32", "16", "56", "08", "04", "35"}:
            continue
        rings = read_shapefile_polygon(shape_data, index)
        paths = []
        for ring in rings:
            # Preserve all source vertices so shared state corners remain exact.
            points = ring
            coords = [
                [round(120 + (lon + 117.2) * 58, 2), round(20 + (42.8 - lat) * 75, 2)]
                for lon, lat in points
            ]
            paths.append(coords)
        if code == "49":
            utah_path_data = " ".join(
                " ".join(("M" if i == 0 else "L") + f"{x} {y}" for i, (x, y) in enumerate(coords)) + " Z"
                for coords in paths
            )
        states.append({"code": code, "paths": paths})
    output.write_text("window.stateMapPaths = " + json.dumps(states, separators=(",", ":")) + ";\n", encoding="utf-8")
    utah_svg.write_text(
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 700 590">'
        f'<path d="{utah_path_data}" fill="#ffffff" fill-rule="evenodd" stroke="#416f8b" stroke-width="2.2" stroke-linejoin="round" stroke-linecap="round" vector-effect="non-scaling-stroke"/>'
        '<text x="448" y="280" text-anchor="middle" fill="#416f8b" fill-opacity=".6" font-family="Arial,sans-serif" font-size="18" font-weight="700" letter-spacing="4">UTAH</text>'
        '</svg>\n', encoding="utf-8"
    )
    print(f"Wrote {len(states)} state outlines to {output}")
    print(f"Wrote static Utah outline to {utah_svg}")


if __name__ == "__main__":
    main()
