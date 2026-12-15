#!/usr/bin/env python3
"""Fetch immutable upstream revisions, apply Risq UI overlays, prepare compose."""
from __future__ import annotations
import argparse
import shutil
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MODULES = ROOT / 'modules'
CURVES_UI_SHA = 'b2ba2d72308e2e12385041ad3582c22c6cd1eef9'
SOURCES = {
    'analytics': ('https://github.com/nikitapantyukhin/npv-analytics.git', '6836b5be7a0c12f946e6aec47781e571f5fdacae'),
    'curves': ('https://github.com/miniMlena/QuantumTeam.git', '3f0bbfee881014f2101a5beaca65d95a32156817'),
    'cashflow': ('https://github.com/delusssion/nosnitches-cashflow.git', '77ca4571e2b355b75919efa6259b9e559c9d1121'),
}

def run(*args: str) -> str:
    print('+', ' '.join(args), flush=True)
    return subprocess.check_output(args, text=True, cwd=ROOT).strip()

def fetch_revision(destination: Path, sha: str) -> None:
    revision = subprocess.run(
        ['git', '-C', str(destination), 'cat-file', '-e', f'{sha}^{{tree}}'],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False,
    )
    if revision.returncode != 0:
        run('git', '-C', str(destination), 'fetch', 'origin', sha)

def install(name: str, url: str, sha: str, update: bool) -> None:
    destination = MODULES / name
    if not (destination / '.git').exists():
        if destination.exists() and any(destination.iterdir()):
            raise RuntimeError(f'{destination} exists and is not a Git working tree')
        run('git', 'clone', url, str(destination))
    if update:
        run('git', '-C', str(destination), 'fetch', 'origin')
    fetch_revision(destination, sha)
    # Checkout a detached immutable upstream revision; never silently track main.
    run('git', '-C', str(destination), 'checkout', '--detach', sha)
    current = run('git', '-C', str(destination), 'rev-parse', 'HEAD')
    if current != sha:
        raise RuntimeError(f'{name}: unexpected SHA {current}')

def patch_curves_ui() -> None:
    curves = MODULES / 'curves'
    static = curves / 'src/api/static'
    fetch_revision(curves, CURVES_UI_SHA)

    def asset(name: str) -> bytes:
        return subprocess.check_output(
            ['git', '-C', str(curves), 'show', f'{CURVES_UI_SHA}:src/api/static/{name}'],
        )

    # Risq uses the editor and its summary from this revision; the assistant
    # depends on a separate API that is not part of this deployment.
    html = asset('curves-ui.html').decode('utf-8')
    editor, assistant, _ = html.partition('  <button id="assistant-toggle"')
    if not assistant:
        raise RuntimeError('Unexpected QuantumTeam editor markup')
    editor = editor.replace('<link rel="stylesheet" href="/assistant-drawer.css">', '')
    editor = editor.replace('Загружаем сохранённые кривые…', 'Выберите торговую дату или загрузите CSV.')
    editor += '  <script src="/curves-ui.js"></script><script src="/ui-shell.js"></script>\n</body></html>\n'
    editor_js = asset('curves-ui.js').decode('utf-8').partition('\n// Чат читает')[0]
    (static / 'curves-ui.html').write_text(editor, 'utf-8')
    (static / 'curves-ui.js').write_text(editor_js, 'utf-8')
    (static / 'curves-ui.css').write_bytes(asset('curves-ui.css'))
    for name in ('ui-shell.js', 't1.png', 'favicon.ico'):
        (static / name).write_bytes(asset(name))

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

    ui_path = base / 'src/components/ui/index.tsx'
    ui = ui_path.read_text('utf-8')
    for brand in ('NPV Analytics', 'Risq'):
        ui = ui.replace(
            '<div className="text-[10px] font-bold tracking-[0.16em] text-faint uppercase mb-2">\n'
            f'          {brand} <span className="text-faint/50 mx-1">/</span> {{crumb}}\n'
            '        </div>',
            '<div className="risq-page-crumb">{crumb}</div>',
        )
    ui = ui.replace('flex items-center gap-2.5 shrink-0', 'flex flex-wrap items-center gap-2.5')
    ui_path.write_text(ui, 'utf-8')

    main_path = base / 'src/main.tsx'
    main = main_path.read_text('utf-8')
    if "risq-theme.css" not in main:
        main = main.replace("import './styles.css'", "import './styles.css'\nimport './risq-theme.css'")
    main_path.write_text(main, 'utf-8')

    index_path = base / 'index.html'
    index = index_path.read_text('utf-8').replace('NPV Analytics', 'Risq — Economic Capital')
    index = index.replace('content="#0C0C0C"', 'content="#eaf7fc"').replace('content="#091527"', 'content="#eaf7fc"')
    index_path.write_text(index, 'utf-8')

    color_updates = {
        'src/components/charts/chartTheme.ts': {
            '#C6F24E': '#0088b9', '#42A5FF': '#0088b9', '#4ADE80': '#147357', '#2DD4BF': '#147357',
            '#5B6B4F': '#005675', '#1D78D6': '#005675', '#E5E7EB': '#587987',
            '#FB7185': '#b52e4b', '#FBBF24': '#a46b1c', '#6B7280': '#506178',
            '#1F1F1F': '#ffffff', '#F5F5F5': '#101c2c', '#0C0C0C': '#ffffff',
            'rgba(255,255,255,0.05)': '#d5e7ee', 'rgba(255,255,255,0.1)': '#cddce5',
            'rgba(198,242,78,': 'rgba(0, 136, 185,', 'rgba(66,165,255,': 'rgba(0, 136, 185,',
        },
        'src/components/ui/button.tsx': {'bg-[#242424]': 'bg-card'},
        'src/features/IntegrationsPage.tsx': {'bg-[#242424]': 'bg-card', 'bg-[#0A0A0A]': 'bg-card2'},
        'src/features/OverviewPage.tsx': {"borderColor: '#171717'": "borderColor: '#ffffff'"},
    }
    for relative_path, substitutions in color_updates.items():
        path = base / relative_path
        content = path.read_text('utf-8')
        for before, after in substitutions.items():
            content = content.replace(before, after)
        path.write_text(content, 'utf-8')

def main() -> None:
    parser = argparse.ArgumentParser(description='Install pinned upstream modules and Risq UI')
    parser.add_argument('--update', action='store_true', help='git fetch pinned revisions before checkout')
    args = parser.parse_args()
    MODULES.mkdir(exist_ok=True)
    for name, (url, sha) in SOURCES.items():
        install(name, url, sha, args.update)
    patch_curves_ui()
    patch_analytics()
    print('\nRisq ready. Run: docker compose up -d --build')

if __name__ == '__main__':
    main()
