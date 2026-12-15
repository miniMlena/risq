from pathlib import Path
import re

ROOT = Path(__file__).resolve().parents[1]
BASE = ROOT / 'modules/analytics/frontend/src/features'

def remove_block(s, marker, tag, start=None):
    pos = s.find(marker)
    if pos < 0:
        return s
    if start is None: start = list(re.finditer(r'<'+tag+r'(?=[\s>])[^>]*>', s[:pos]))[-1].start()
    depth = 0
    for m in re.finditer(r'</?'+tag+r'(?=[\s>])[^>]*>', s[start:]):
        if m.group().startswith('</'): depth -= 1
        elif not m.group().endswith('/>'): depth += 1
        if depth == 0:
            return s[:start]+s[start+m.end():]
    raise ValueError(marker)

def clean():
    for name, markers in {
        'GeneratorPage': [('Воспроизводимый режим','div',0),('Ограничения внешнего движка','div',1)],
        'CurvesPage': [('Важное ограничение','div',1),('Данные не генерируются автоматически','div',0)],
        'AnalysisPage': [('Метод факторного разложения','div',1)],
        'OverviewPage': [('Возможности платформы','Card',0)],
    }.items():
        p=BASE/(name+'.tsx'); s=p.read_text('utf-8')
        for marker,tag,parent in markers:
            if parent and marker in s:
                # select outer callout using its distinctive class before inner div
                pos=s.index(marker); start=s.rfind('<div className="rounded-panel',0,pos)
                if start<0: raise ValueError(marker)
                s=remove_block(s,marker,tag,start)
            else: s=remove_block(s,marker,tag)
        s=re.sub(r'(?m)^.*const capabilities = useQuery\(.*\)\s*\n','',s) if name=='OverviewPage' else s
        s=re.sub(r'(?m)^\s*<div className="flex items-center gap-2 text-\[11px\] text-lime mt-4">\s*<Check[^>]* /> Диапазоны и доли проверит backend перед сохранением\s*</div>','',s)
        p.write_text(s,'utf-8')
    replacements={'Реальный расчёт':'Рассчитано','Только сохранённый результат':'Последний расчёт','Генератор создаст воспроизводимый набор сделок':'Создайте портфель','Создайте воспроизводимый портфель в генераторе':'Создайте портфель в генераторе','Запустите реальный cfgen из карточки портфеля':'Запустите расчёт портфеля','Исходные события cfgen':'Платёжные события','Исходные поля контракта nosnitches':'Исходные параметры сделки','Частичный или отсутствующий расчёт не подменяется примерными платежами':'Нет рассчитанных платежей','Получите реальный снимок сервиса кривых':'Загрузите рыночную кривую','Фактические записи backend':'Загруженные наборы'}
    for p in BASE.glob('*.tsx'):
        s=p.read_text('utf-8')
        for a,b in replacements.items(): s=s.replace(a,b)
        # remove unused named imports after removing callouts (only known identifiers)
        for ident in ('Info','AlertTriangle','StatusBadge','Check'):
            if len(re.findall(r'\b'+ident+r'\b',s))==1:
                s=re.sub(r'\b'+ident+r',\s*','',s,count=1) if re.search(r'import[^\n]*\b'+ident+r',',s) else re.sub(r',\s*'+ident+r'(?=\s*})','',s,count=1)
        p.write_text(s,'utf-8')

if __name__=='__main__':
    clean()
    print('Risq UI cleanup applied')
