"""Single-file report with offline charts and an expandable ledger."""

from datetime import date

from .engine import CASH, HERE


def money(n):
    return f'{n:.2f} €'.replace('.', ',').replace('-', '−')


def short(s):
    return date.fromisoformat(s).strftime('%d/%m')


def chart(curve):
    points = [['', CASH, CASH]] + curve
    low = min(row[1] for row in points)
    high = max(row[1] for row in points)
    pad = max(1, (high - low) * 0.15)
    low, high = low - pad, high + pad

    def x(i):
        return 80 + 810 * i / (len(points) - 1)

    def y(v):
        return 21 + 167 * (high - v) / (high - low)

    svg = [
        '<svg viewBox="0 0 920 232" role="img" aria-label="Υπόλοιπο στρατηγικής ανά ημέρα, σε ευρώ">'
    ]
    for i in range(5):
        val = low + (high - low) * i / 4
        svg.append(
            f'<path d="M80 {y(val)}H890" stroke="#dce5eb"/><text x="4" y="{y(val) + 5}">{money(val)[:-2]}</text>'
        )
    line = ' '.join(f'{x(i):.1f},{y(v):.1f}' for i, (_, v, _) in enumerate(points))
    svg.append(
        f'<polygon points="80,188 {line} 890,188" fill="#05a489" opacity=".09"/>'
    )
    svg.append(f'<path d="M80 {y(CASH)}H890" stroke="#657994" stroke-dasharray="6 4"/>')
    svg.append(
        f'<polyline points="{line}" fill="none" stroke="#007464" stroke-width="3" stroke-linejoin="round"/>'
    )
    for i in sorted({1 + round(j * (len(curve) - 1) / 5) for j in range(6)}):
        svg.append(
            f'<text x="{x(i)}" y="221" text-anchor="middle">{short(points[i][0])}</text>'
        )
    svg.append(f'<circle cx="890" cy="{y(points[-1][1])}" r="5" fill="#007464"/></svg>')
    return ''.join(svg)


def section(key, title, r):
    dates = r['curve']
    if not dates:
        return f'<section><h2>{title}</h2><p>0/90 ημέρες · 500,00 € αρχικό υπόλοιπο. Δεν έχει καταγραφεί ακόμη πλήρης ημέρα UTC.</p></section>'
    trades = r['trades']
    wins = sum(t['net'] > 0 for t in trades)
    sign = 'loss' if r['net'] < 0 else 'gain'
    period = f'{dates[0][0]} – {dates[-1][0]} · {len(dates)} ημέρες UTC'
    dd = f'{100 * r["maxdd"]:.2f}%'.replace('.', ',')
    metrics = [
        ('Προ κόστους', money(r['gross'])),
        ('Συνολικό κόστος', money(r['cost'])),
        ('Κερδοφόρες πράξεις', f'{wins} / {len(trades)}'),
        ('Μέγιστη υποχώρηση', dd),
    ]
    boxes = ''.join(f'<div>{k}<b>{v}</b></div>' for k, v in metrics)
    names = {'close': 'Τέλος ημέρας', 'stop': 'Όριο ζημιάς'}
    ledger = ''.join(
        f"""<tr><td>{t['entry_utc']}</td><td>{t['exit_bar_utc'][-5:]}</td>
        <td>{names[t['reason']]}</td><td>{money(t['gross'])}</td><td>{money(t['cost'])}</td>
        <td>{money(t['net'])}</td><td>{money(t['balance'])}</td></tr>"""
        for t in reversed(trades)
    )
    chart_html = chart(dates) if len(dates) > 1 else ''
    flag = (
        '<p>Παύση νέων θέσεων λόγω υποχώρησης στα 450 € ή χαμηλότερα.</p>'
        if r['halted']
        else ''
    )
    return f"""<section id="{key}"><div class="top"><div><h2>{title}</h2><span>{period}</span></div>
    <div class="total">{money(r['balance'])}<span class="{sign}">Καθαρά {money(r['net'])}</span></div></div>
    {flag}<div class="grid">{boxes}</div>
    <div class="wide">{chart_html}</div>
    <p>Μετρητά <strong>500,00 €</strong> &nbsp; / &nbsp; Διακράτηση BTC με όλο το κεφάλαιο <strong>{money(r['hold'])}</strong></p>
    <details><summary>Πράξεις ({len(trades)}) · Ώρες UTC</summary><div class="wide"><table>
    <thead><tr><th>Είσοδος</th><th>Έξοδος</th><th>Αιτία</th><th>Μικτά</th><th>Κόστη</th><th>Καθαρά</th><th>Υπόλοιπο</th></tr></thead>
    <tbody>{ledger}</tbody></table></div></details></section>"""


def dashboard(results):
    headings = {
        'history': 'Ιστορική δοκιμή',
        'control': 'Εβδομάδα ελέγχου',
        'forward': 'Πείραμα 90 ημερών',
    }
    order = (
        ['forward', 'history', 'control']
        if results['forward']['days']
        else ['history', 'control', 'forward']
    )
    content = ''.join(section(key, headings[key], results[key]) for key in order)
    return (
        (HERE / 'layout.html')
        .read_text(encoding='utf-8')
        .replace('%%SECTIONS%%', content)
    )
