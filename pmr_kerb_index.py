"""Write a portable, searchable index of the kerb texture sources."""

from base64 import b64encode
from collections import defaultdict
from html import escape
from struct import pack
from zlib import compress, crc32


def preview_url(pixels):
    def chunk(kind, data):
        return pack(">I", len(data)) + kind + data + pack(">I", crc32(kind + data))

    size = 128
    rows = bytearray()
    for y in reversed(range(size)):
        rows.append(0)
        start = y * size * 4
        for x in range(start, start + size * 4, 4):
            rows.extend(round(255 * min(1, max(0, value))) for value in pixels[x:x + 3])
    png = b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", pack(">IIBBBBB", size, size, 8, 2, 0, 0, 0))
    png += chunk(b"IDAT", compress(rows)) + chunk(b"IEND", b"")
    return "data:image/png;base64," + b64encode(png).decode("ascii")


def write_kerb_index(path, assets, sources, previews):
    usages = defaultdict(list)
    for asset in assets:
        for texture, role in zip(asset.paths, ("Albedo", "ORH / ORM", "Normal")):
            usages[texture].append((asset.name, role, asset.note,
                                    "Strip preset" if asset.uv else "Original UV layout"))

    rows = []
    for source, root, textures in sources:
        for texture in textures:
            usage = usages[texture]
            detail = "<br>".join(escape(f"PMR {name} · {role} · {note}")
                                 for name, role, note, _ in usage) or "Source texture"
            mode = usage[0][3] if usage and usage[0][1] == "Albedo" else "Auxiliary"
            image = ""
            if texture in previews:
                image = f'<img loading="lazy" alt="" src="{preview_url(previews[texture])}">'
            rows.append(
                f'<tr data-mode="{mode}"><td>{image}</td><td>{source}</td>'
                f'<td><strong>{escape(texture.name)}</strong><br>'
                f'<a href="{escape(texture.as_uri())}">{escape(texture.relative_to(root).as_posix())}</a></td>'
                f'<td>{detail}</td></tr>'
            )
    roots = "".join(f"<dt>{source}</dt><dd>{escape(root.as_posix())}</dd>" for source, root, _ in sources)
    path.write_text(HEADER + roots + CONTROLS + "\n".join(rows) + FOOTER, encoding="utf-8")


HEADER = """<!doctype html>
<html lang="en">
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>PMR Kerb Texture Index</title>
<style>
:root { color-scheme: light dark; font-family: system-ui, sans-serif; }
body { max-width: 76rem; margin: 2rem auto; padding: 0 1rem; }
h1 { margin-bottom: .5rem; }
dl { display: grid; grid-template-columns: max-content 1fr; gap: .25rem 1rem; }
dd { margin: 0; overflow-wrap: anywhere; }
.filters { display: flex; flex-wrap: wrap; align-items: end; gap: 1rem; padding: .7rem 0; }
.filters label { display: grid; gap: .25rem; }
input, select { font: inherit; padding: .4rem; }
input { width: min(24rem, 75vw); }
.results { overflow-x: auto; }
table { width: 100%; border-collapse: collapse; }
th, td { padding: .55rem; text-align: left; border-bottom: 1px solid GrayText; }
td:nth-child(3) { overflow-wrap: anywhere; }
td img { width: 5rem; height: 5rem; object-fit: contain; display: block; }
</style>
<main>
<h1>PMR Kerb Texture Index</h1>
<p>Search by texture, track, or Blender material name. The index includes source maps and kerb atlases for future use.</p>
<dl>
"""

CONTROLS = """</dl>
<div class="filters">
  <label>Search <input id="search" type="search" placeholder="e.g. low blue, orlando, orh"></label>
  <label>UV layout <select id="mode">
    <option>All textures</option><option>Strip preset</option><option>Original UV layout</option><option>Auxiliary</option>
  </select></label>
  <output id="count" aria-live="polite"></output>
</div>
<div class="results"><table><thead><tr>
<th scope="col">Preview</th><th scope="col">Source</th><th scope="col">Texture</th><th scope="col">Library usage</th>
</tr></thead><tbody>
"""

FOOTER = """</tbody></table></div>
</main>
<script>
const search = document.querySelector("#search");
const mode = document.querySelector("#mode");
const count = document.querySelector("#count");
const rows = Array.from(document.querySelectorAll("tbody tr"), row => ({
  row, text: row.textContent.toLowerCase()
}));
function filter() {
  const words = search.value.toLowerCase().trim().split(/\\s+/);
  let shown = 0;
  for (const {row, text} of rows) {
    row.hidden = !words.every(word => text.includes(word)) ||
                 (mode.selectedIndex !== 0 && row.dataset.mode !== mode.value);
    if (!row.hidden) shown++;
  }
  count.value = shown + " of " + rows.length + " textures";
}
search.addEventListener("input", filter);
mode.addEventListener("change", filter);
filter();
</script>
</html>
"""
