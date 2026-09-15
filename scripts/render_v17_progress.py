"""Render a public JSONL progress snapshot; not a live stream or certification."""
import argparse
import json
from pathlib import Path
from scripts.v17_public_progress import reduce_progress


def render(events):
    worlds = {}
    identity = None
    for event in events:
        current_identity = (event.get('run_id'), event.get('commit'))
        if identity is not None and current_identity != identity:
            raise ValueError('Mixed runs in snapshot')
        identity = current_identity
        world = event.get('world')
        current = reduce_progress(worlds.get(world), event)
        worlds[world] = current
    cards = []
    for world, item in sorted(worlds.items()):
        cards.append(f'''<article><h2>World {world}</h2>
<p>Worker {item['worker']} · Island {item['island']} · Generation {item['generation']}</p>
<p>{item['state']} · {item['evaluations']} / {item['budget']} evaluations</p>
<progress aria-label="World {world} evaluations" max="{item['budget']}" value="{item['evaluations']}"></progress>
<p>Event sequence {item['sequence']}</p></article>''')
    # All interpolated values were validated as integers, SHA or fixed enum.
    provenance = '尚未載入事件；沒有正在執行的證據' if identity is None else f'Run {identity[0]} · Commit {identity[1]}'
    return '''<!doctype html><html lang="zh-Hant"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>v17 搜尋觀測面板</title><style>
body{font:16px system-ui;background:#101820;color:#edf4f7;margin:0;padding:24px}
main{max-width:1100px;margin:auto} .grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(260px,1fr));gap:16px}
article{background:#1b2935;padding:18px;border-radius:12px}h2{font-size:19px}
p{overflow-wrap:anywhere}progress{width:100%;accent-color:#62cdb4}
</style><main><h1>v17 搜尋觀測面板</h1>
<p>檔案快照 · 非即時連線 · 非策略認證</p>
<p>績效、DNA 與交易維持封存。COMPLETED 只表示計算完成。</p>
<p>''' + provenance + '</p><section class="grid">' + ''.join(cards) + '</section></main></html>'


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('events', type=Path)
    parser.add_argument('output', type=Path)
    args = parser.parse_args()
    events = [json.loads(line) for line in args.events.read_text().splitlines() if line.strip()]
    html = render(events)
    with args.output.open('x', encoding='utf-8') as output:
        output.write(html)
