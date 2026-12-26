"""Static practice cards. No external pages, images or scripts."""

CARDS = {
    "text": ("Copy the word", "PEAR", '<input id="answer" maxlength="8">', "PEAR"),
    "choice": ("Select the matching shape", "▲",
               '<button value="1">●</button><button value="2">▲</button>', "2"),
    "slider": ("Set the slider to the shown number", "6",
               '<input id="answer" type="range" min="0" max="10" value="0">', "6"),
    "rotation": ("Turn the arrow clockwise to point up", "→",
                 '<button id="turn">Turn 90°</button>', "3"),
}


def card(kind: str) -> str:
    title, symbol, controls, expected = CARDS[kind]
    return f"""<!doctype html><meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'">
<style>body {{font:22px sans-serif;text-align:center}} button,input {{font-size:28px;margin:12px}}
#symbol {{font:bold 64px monospace;margin:30px}}</style>
<h2>{title}</h2><div id="symbol">{symbol}</div>{controls}
<button id="check">Check</button><output id="state">ready</output>
<script>
let value = 0;
const turn = document.querySelector('#turn');
if (turn) turn.onclick = () => {{
  value = (value + 1) % 4;
  document.querySelector('#symbol').textContent = '→↓←↑'[value];
}};
for (const item of document.querySelectorAll('[value]:is(button)'))
  item.onclick = () => {{ value = item.value; }};
const check = document.querySelector('#check');
check.onclick = () => {{
  const answer = document.querySelector('#answer')?.value ?? String(value);
  check.disabled = answer === '{expected}';
  document.querySelector('#state').textContent = check.disabled ? 'confirmed' : 'retry';
}};
</script>"""
