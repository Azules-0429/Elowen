
from pathlib import Path

BASE = Path(__file__).resolve().parent
ICONS = BASE / "assets" / "icons"

ICONS.mkdir(parents=True, exist_ok=True)

icons = {
    "home": '<path d="M3 10l9-7 9 7v11H3z"/><path d="M9 21v-7h6v7"/>',

    "folder": '<path d="M3 5h7l3 3h8v12H3z"/>',

    "briefcase": '<rect x="3" y="7" width="18" height="14" rx="2"/><path d="M8 7V3h8v4M3 13h18"/>',

    "layers": '<path d="M12 3l10 5-10 5L2 8zM2 12l10 5 10-5M2 16l10 5 10-5"/>',

    "chat": '<path d="M21 11a9 9 0 0 1-9 9H3l2-5a9 9 0 1 1 16-4z"/>',

    "users": '<circle cx="9" cy="7" r="3"/><path d="M2 21v-3a7 7 0 0 1 14 0v3M17 4a3 3 0 0 1 0 6M18 14a5 5 0 0 1 4 5v2"/>',

    "image": '<rect x="3" y="3" width="18" height="18" rx="2"/><circle cx="8" cy="8" r="2"/><path d="M3 17l6-6 5 5 3-3 4 4"/>',

    "calendar": '<rect x="3" y="5" width="18" height="16" rx="2"/><path d="M7 2v6M17 2v6M3 11h18"/>',

    "search": '<circle cx="10" cy="10" r="7"/><path d="M15 15l6 6"/>',

    "report": '<path d="M5 2h10l5 5v15H5zM15 2v6h5M8 12h9M8 16h9"/>',

    "check": '<circle cx="12" cy="12" r="9"/><path d="M7 12l3 3 7-7"/>',

    "shield": '<path d="M12 2l9 4v7c0 5-9 9-9 9s-9-4-9-9V6z"/><path d="M8 12l3 3 5-6"/>',

    "network": '<circle cx="12" cy="12" r="3"/><circle cx="4" cy="4" r="2"/><circle cx="20" cy="4" r="2"/><circle cx="4" cy="20" r="2"/><circle cx="20" cy="20" r="2"/><path d="M6 6l4 4M18 6l-4 4M6 18l4-4M18 18l-4-4"/>',

    "history": '<path d="M3 12a9 9 0 1 0 3-7M3 3v6h6M12 7v6l4 2"/>',
}

colors = {
    "light": "#E5F1DF",
    "green": "#34743B",
    "dark": "#173D30",
}

for name, content in icons.items():
    for variant, color in colors.items():
        svg = (
            '<svg xmlns="http://www.w3.org/2000/svg" '
            'viewBox="0 0 24 24" fill="none" '
            f'stroke="{color}" stroke-width="1.6" '
            'stroke-linecap="round" '
            'stroke-linejoin="round">'
            f'{content}</svg>'
        )

        path = ICONS / f"{name}_{variant}.svg"
        path.write_text(svg, encoding="utf-8")

logo = """
<svg xmlns="http://www.w3.org/2000/svg"
     viewBox="0 0 100 110">

  <g fill="none"
     stroke="#D9EED0"
     stroke-width="2.5"
     stroke-linecap="round">

    <path d="M50 88V22"/>
    <path d="M50 70L23 49L17 27"/>
    <path d="M50 54L76 32L82 13"/>
    <path d="M50 38L34 18"/>
    <path d="M50 78L76 62L88 48"/>
    <path d="M50 88L28 103"/>
    <path d="M50 88L72 103"/>
  </g>

  <g fill="#A9D56E">
    <circle cx="17" cy="27" r="5"/>
    <circle cx="34" cy="18" r="5"/>
    <circle cx="82" cy="13" r="5"/>
    <circle cx="88" cy="48" r="5"/>
    <circle cx="23" cy="49" r="4"/>
    <circle cx="76" cy="32" r="4"/>

    <ellipse cx="12" cy="17" rx="5" ry="9"
             transform="rotate(-35 12 17)"/>

    <ellipse cx="88" cy="8" rx="4" ry="8"
             transform="rotate(40 88 8)"/>

    <ellipse cx="91" cy="40" rx="4" ry="8"
             transform="rotate(45 91 40)"/>
  </g>
</svg>
"""

(ICONS / "elowen_logo.svg").write_text(
    logo,
    encoding="utf-8"
)

botanical = """
<svg xmlns="http://www.w3.org/2000/svg"
     viewBox="0 0 200 240">

  <g stroke="#B8D3B1"
     stroke-width="2"
     fill="none">

    <path d="M195 240Q108 170 130 45"/>
    <path d="M150 180Q95 130 50 112"/>
    <path d="M130 130Q164 92 172 63"/>
    <path d="M170 210Q112 202 76 174"/>
  </g>

  <g fill="#D7E6D2">
    <ellipse cx="127" cy="35"
             rx="9" ry="26"
             transform="rotate(-15 127 35)"/>

    <ellipse cx="106" cy="85"
             rx="11" ry="29"
             transform="rotate(-35 106 85)"/>

    <ellipse cx="157" cy="94"
             rx="10" ry="27"
             transform="rotate(40 157 94)"/>

    <ellipse cx="64" cy="115"
             rx="12" ry="30"
             transform="rotate(-65 64 115)"/>

    <ellipse cx="99" cy="157"
             rx="11" ry="28"
             transform="rotate(-50 99 157)"/>

    <ellipse cx="170" cy="160"
             rx="12" ry="30"
             transform="rotate(36 170 160)"/>

    <ellipse cx="82" cy="188"
             rx="11" ry="27"
             transform="rotate(-65 82 188)"/>
  </g>
</svg>
"""

(ICONS / "botanical.svg").write_text(
    botanical,
    encoding="utf-8"
)

print(f"Recursos graficos creados: {len(list(ICONS.glob('*.svg')))}")
