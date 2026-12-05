#!/usr/bin/env python3
"""Fetch immutable upstream revisions, apply Risq UI overlays, prepare compose."""
from __future__ import annotations
import argparse
import shutil
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MODULES = ROOT / 'modules'
SOURCES = {
    'analytics': ('https://github.com/nikitapantyukhin/npv-analytics.git', '6836b5be7a0c12f946e6aec47781e571f5fdacae'),
    'curves': ('https://github.com/miniMlena/QuantumTeam.git', '3f0bbfee881014f2101a5beaca65d95a32156817'),
    'cashflow': ('https://github.com/delusssion/nosnitches-cashflow.git', '77ca4571e2b355b75919efa6259b9e559c9d1121'),
}

def run(*args: str) -> str:
    print('+', ' '.join(args), flush=True)
    return subprocess.check_output(args, text=True, cwd=ROOT).strip()

def install(name: str, url: str, sha: str, update: bool) -> None:
    destination = MODULES / name
    if not (destination / '.git').exists():
        if destination.exists() and any(destination.iterdir()):
            raise RuntimeError(f'{destination} exists and is not a Git working tree')
        run('git', 'clone', url, str(destination))
    if update:
        run('git', '-C', str(destination), 'fetch', 'origin')
    # Checkout a detached immutable upstream revision; never silently track main.
    run('git', '-C', str(destination), 'checkout', '--detach', sha)
    current = run('git', '-C', str(destination), 'rev-parse', 'HEAD')
    if current != sha:
        raise RuntimeError(f'{name}: unexpected SHA {current}')

def patch_analytics() -> None:
    base = MODULES / 'analytics' / 'frontend'
    overlay = ROOT / 'overlays' / 'frontend'
    for source in overlay.rglob('*'):
        if source.is_file():
            rel = source.relative_to(overlay)
            target = base / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, target)
            print('overlay:', target.relative_to(ROOT))

    app_path = base / 'src/app/App.tsx'
    app = app_path.read_text('utf-8')
    if 'RisqCalculatorPage' not in app:
        app = "import { RisqCalculatorPage } from '../features/RisqCalculatorPage'\nimport { RisqQuantumPage } from '../features/RisqQuantumPage'\n" + app
        app = app.replace('<Route path="/generator" element={<GeneratorPage />} />',
            '<Route path="/generator" element={<GeneratorPage />} />\n'
            '    <Route path="/calculator" element={<RisqCalculatorPage />} />\n'
            '    <Route path="/quantum-editor" element={<RisqQuantumPage />} />')
    app_path.write_text(app, 'utf-8')

    side_path = base / 'src/components/layout/Sidebar.tsx'
    side = side_path.read_text('utf-8')
    if "path: '/calculator'" not in side:
        side = side.replace("{path: '/generator', icon: Sparkles, label: 'Генератор сделок'},",
        "{path: '/generator', icon: Sparkles, label: 'Генератор сделок'},\n"
        "  {path: '/calculator', icon: Briefcase, label: 'Калькулятор'},")
    if "path: '/quantum-editor'" not in side:
        side = side.replace("{path: '/curves', icon: ChartSpline, label: 'Кривые ставок'},",
        "{path: '/curves', icon: ChartSpline, label: 'Кривые и дисконтирование'},\n"
        "  {path: '/quantum-editor', icon: ChartSpline, label: 'Редактор кривых MOEX'},")
    side = side.replace("NPV<span className=\"text-lime\">·</span><span className=\"text-muted font-semibold\">Analytics</span>",
                        "Risq<span className=\"text-lime\">.</span><span className=\"text-muted font-semibold text-xs\">Risk Platform</span>")
    side = side.replace('Проект · Спринт 03', 'Risq · Integrated Platform')
    side = side.replace('Команда «пацаны»', 'CF · MOEX · NPV · Analytics')
    side_path.write_text(side, 'utf-8')

    layout_path = base / 'src/components/Layout.tsx'
    layout = layout_path.read_text('utf-8').replace('NPV Analytics · Спринт 03', 'Risq · Economic Capital')
    layout_path.write_text(layout, 'utf-8')

    ui_path = base / 'src/components/ui/index.tsx'
    ui = ui_path.read_text('utf-8').replace('NPV Analytics <span', 'Risq <span')
    ui_path.write_text(ui, 'utf-8')

    main_path = base / 'src/main.tsx'
    main = main_path.read_text('utf-8')
    if "risq-theme.css" not in main:
        main = main.replace("import './styles.css'", "import './styles.css'\nimport './risq-theme.css'")
    main_path.write_text(main, 'utf-8')

    index_path = base / 'index.html'
    index = index_path.read_text('utf-8').replace('NPV Analytics', 'Risq — Economic Capital').replace('content="#0C0C0C"', 'content="#091527"')
    index_path.write_text(index, 'utf-8')

    theme_path = base / 'src/components/charts/chartTheme.ts'
    theme = theme_path.read_text('utf-8')
    substitutions = {
        '#C6F24E': '#42A5FF', '#4ADE80': '#2DD4BF', '#5B6B4F': '#1D78D6',
        '#A8D432': '#1D78D6', 'rgba(198,242,78,0.25)': 'rgba(66,165,255,0.25)',
        'rgba(198,242,78,0)': 'rgba(66,165,255,0)',
        'rgba(198,242,78,0.35)': 'rgba(66,165,255,0.35)',
    }
    for before, after in substitutions.items():
        theme = theme.replace(before, after)
    theme_path.write_text(theme, 'utf-8')

def main() -> None:
    parser = argparse.ArgumentParser(description='Install pinned upstream modules and Risq UI')
    parser.add_argument('--update', action='store_true', help='git fetch pinned revisions before checkout')
    args = parser.parse_args()
    MODULES.mkdir(exist_ok=True)
    for name, (url, sha) in SOURCES.items():
        install(name, url, sha, args.update)
    patch_analytics()
    print('\nRisq ready. Run: docker compose up -d --build')

if __name__ == '__main__':
    main()
