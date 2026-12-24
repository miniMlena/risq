#!/usr/bin/env python3
"""Install pinned, independently versioned upstreams and apply Risq overlays.

Upstream curve UI is no longer rewritten: all current QuantumTeam features,
including the assistant, are part of the source checkout.
"""
from __future__ import annotations

import argparse
import shutil
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MODULES = ROOT / 'modules'
SOURCES = {
    'analytics': ('https://github.com/nikitapantyukhin/npv-analytics.git', '617ea8811bc78d96ace292004ebd6fdd168e1730'),
    'curves': ('https://github.com/miniMlena/QuantumTeam.git', 'b2ba2d72308e2e12385041ad3582c22c6cd1eef9'),
    'cashflow': ('https://github.com/delusssion/nosnitches-cashflow.git', '4689f297a7c10fa0faa6c59337371d07f8798c26'),
}


def run(*args: str) -> str:
    print('+', ' '.join(args), flush=True)
    return subprocess.check_output(args, text=True, cwd=ROOT).strip()


def git_at(folder: Path, *args: str) -> str:
    return run('git', '-C', str(folder), *args)


def install(name: str, url: str, sha: str, replace_generated: bool) -> None:
    destination = MODULES / name
    if not (destination / '.git').exists():
        if destination.exists() and any(destination.iterdir()):
            raise RuntimeError(f'{destination} exists but is not a Git working tree')
        run('git', 'clone', url, str(destination))

    current = git_at(destination, 'rev-parse', 'HEAD')
    dirty = bool(git_at(destination, 'status', '--porcelain', '--untracked-files=no'))
    if dirty:
        # Analytics always becomes dirty after applying tracked Risq overlays.
        # Never silently delete modifications when switching source revisions.
        if not replace_generated:
            raise RuntimeError(
                f'{name} has modified tracked files. They may contain your edits. '
                'Back up changes, then explicitly run: '
                'python3 scripts/bootstrap.py --replace-generated'
            )
        print('WARNING: reverting tracked changes in generated module', name, flush=True)
        git_at(destination, 'reset', '--hard', 'HEAD')
    if current != sha:
        # Commit SHA is immutable; no automatic rebasing onto upstream main.
        try:
            git_at(destination, 'cat-file', '-e', sha + '^{commit}')
        except subprocess.CalledProcessError:
            git_at(destination, 'fetch', 'origin', sha)
        git_at(destination, 'checkout', '--detach', sha)
    if git_at(destination, 'rev-parse', 'HEAD') != sha:
        raise RuntimeError(f'{name}: expected commit {sha}')


def overlay_frontend() -> None:
    base = MODULES / 'analytics' / 'frontend'
    overlay = ROOT / 'overlays' / 'frontend'
    for source in overlay.rglob('*'):
        if source.is_file():
            target = base / source.relative_to(overlay)
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, target)

    app_path = base / 'src/app/App.tsx'
    app = app_path.read_text(encoding='utf-8')
    if "RisqCalculatorPage" not in app:
        app = "import { RisqCalculatorPage } from '../features/RisqCalculatorPage'\n" + app
    if "RisqQuantumPage" not in app:
        app = "import { RisqQuantumPage } from '../features/RisqQuantumPage'\n" + app
    if 'path="/calculator"' not in app:
        needle = '<Route path="/generator" element={<GeneratorPage />} />'
        if needle not in app: raise RuntimeError('Upstream App.tsx route layout changed')
        app = app.replace(needle, needle + '\n    <Route path="/calculator" element={<RisqCalculatorPage />} />\n    <Route path="/quantum-editor" element={<RisqQuantumPage />} />')
    app_path.write_text(app, encoding='utf-8')

    ui_path = base / 'src/components/ui/index.tsx'
    ui = ui_path.read_text(encoding='utf-8')
    for brand in ('NPV Analytics', 'Risq'):
        before = ('<div className="text-[10px] font-bold tracking-[0.16em] text-faint uppercase mb-2">\n'
                  f'          {brand} <span className="text-faint/50 mx-1">/</span> {{crumb}}\n'
                  '        </div>')
        ui = ui.replace(before, '<div className="risq-page-crumb">{crumb}</div>')
    ui = ui.replace('flex items-center gap-2.5 shrink-0', 'flex flex-wrap items-center gap-2.5')
    ui_path.write_text(ui, encoding='utf-8')

    main_path = base / 'src/main.tsx'
    main = main_path.read_text(encoding='utf-8')
    if "import './risq-theme.css'" not in main:
        main = main.replace("import './styles.css'", "import './styles.css'\nimport './risq-theme.css'")
    main_path.write_text(main, encoding='utf-8')

    index_path = base / 'index.html'
    html = index_path.read_text(encoding='utf-8').replace('NPV Analytics', 'Risq - Economic Capital')
    html = html.replace('content="#0C0C0C"', 'content="#eaf7fc"')
    index_path.write_text(html, encoding='utf-8')

    color_updates = {
        'src/components/charts/chartTheme.ts': {
            '#C6F24E': '#0088b9', '#42A5FF': '#0088b9', '#4ADE80': '#147357',
            '#2DD4BF': '#147357', '#5B6B4F': '#005675', '#1D78D6': '#005675',
            '#E5E7EB': '#587987', '#FB7185': '#b52e4b', '#FBBF24': '#a46b1c',
            '#6B7280': '#506178', '#1F1F1F': '#ffffff', '#F5F5F5': '#101c2c',
            '#0C0C0C': '#ffffff', 'rgba(255,255,255,0.05)': '#d5e7ee',
            'rgba(255,255,255,0.1)': '#cddce5',
            'rgba(198,242,78,': 'rgba(0, 136, 185,',
            'rgba(66,165,255,': 'rgba(0, 136, 185,',
        },
        'src/components/ui/button.tsx': {'bg-[#242424]': 'bg-card'},
        'src/features/IntegrationsPage.tsx': {'bg-[#242424]': 'bg-card', 'bg-[#0A0A0A]': 'bg-card2'},
        'src/features/OverviewPage.tsx': {"borderColor: '#171717'": "borderColor: '#ffffff'"},
    }
    for name, changes in color_updates.items():
        file = base / name
        data = file.read_text(encoding='utf-8')
        for before, after in changes.items():
            data = data.replace(before, after)
        file.write_text(data, encoding='utf-8')


def neutral_ui() -> None:
    base = MODULES / 'analytics' / 'frontend' / 'src'
    changes = {
        'components/Layout.tsx': {"  {to: '/integrations', label: 'Интеграции', icon: Database},": "  {to: '/integrations?tab=sources', label: 'Данные', icon: Database},", "Кривые и дисконты": "Оценка стоимости", "Редактор MOEX": "Кривые ставок"},
        'components/layout/Topbar.tsx': {},
        'features/RisqCalculatorPage.tsx': {'crumb="Nosnitches"': 'crumb=""', 'Сверки и журнал': 'История расчётов', '/integrations?tab=logs': '/integrations?tab=runs'},
        'features/RisqQuantumPage.tsx': {'crumb="QuantumTeam"': 'crumb=""', 'Редактор кривых MOEX': 'Кривые доходности и сценарии', 'Кривые и NPV': 'Оценка стоимости', 'Кривые доходностей и стресс-сценарии QuantumTeam': 'Кривые доходностей и стресс-сценарии'},
        'features/CurvesPage.tsx': {'QuantumTeam': 'сервиса кривых', 'title="Кривые ставок"': 'title="Оценка стоимости и рыночные данные"'},
        'features/IntegrationsPage.tsx': {"const tab = params.get('tab') || 'connections'": "const tab = ['sources', 'runs'].includes(params.get('tab') || '') ? params.get('tab') : 'sources'", "{key: 'connections', label: 'Подключения'}, ": '', ", {key: 'logs', label: 'Проверки и журнал'}": '', 'Данные и интеграции': 'Данные и история расчётов', 'Подключения, загрузка данных, запуски вычислений и диагностика': 'Загрузка рыночных данных и история вычислений', 'Фактические записи backend': 'Загруженные наборы'},
    }
    for name, replacements in changes.items():
        path = base / name
        data = path.read_text('utf-8')
        for before, after in replacements.items():
            data = data.replace(before, after)
        if name == 'components/layout/Topbar.tsx':
            import re
            data = re.sub(r'<div className="risq-integrations">.*?</div>', '', data, flags=re.S)
            start = data.index('type IntegrationStatus')
            end = data.index('export function Topbar', start)
            data = data[:start] + data[end:]
            data = '\n'.join(line for line in data.split('\n') if "queryKey: ['integration-status']" not in line)
        path.write_text(data, 'utf-8')
    theme = base / 'risq-theme.css'
    theme.write_text(theme.read_text('utf-8') + '\n.risq-main .risq-page-crumb { display: none; }\n', 'utf-8')
    html = MODULES / 'curves/src/api/static/curves-ui.html'
    html.write_text(html.read_text('utf-8').replace('QuantumTeam', 'Risq').replace('Передайте кривые в модуль калькулятора', 'Экспорт рыночных данных и сценариев'), 'utf-8')


def main() -> None:
    parser = argparse.ArgumentParser(description='Install pinned upstreams and Risq overlays')
    parser.add_argument('--replace-generated', action='store_true',
                        help='Explicitly DISCARD tracked changes in generated modules before upgrading')
    args = parser.parse_args()
    MODULES.mkdir(exist_ok=True)
    for name, (url, sha) in SOURCES.items():
        install(name, url, sha, args.replace_generated)
    # Preserve all official QuantumTeam static assets and assistant code.
    overlay_frontend()
    neutral_ui()
    print('Risq modules prepared. Next: python3 scripts/doctor.py && docker compose up -d --build')


if __name__ == '__main__':
    main()
