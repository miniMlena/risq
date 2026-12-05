import {useQuery} from '@tanstack/react-query'
import {Link} from 'react-router-dom'
import {Activity, ArrowRight, BriefcaseBusiness, Calculator, FileCheck2, Layers3} from 'lucide-react'
import {api, formatDate} from '../lib/api'
import {Badge, Card, CardHeader, EmptyState, ErrorState, PageHeader} from '../components/ui'

type Portfolio = {id:string;name:string;version?:{deal_count:number;valuation_date:string};last_run?:{status:string;type:string}}
type Run = {run_id:string;status:string;stage:string;type:string;valuation_date?:string}

export function RisqCalculatorPage() {
  const portfolios = useQuery({queryKey:['portfolios'],queryFn:()=>api<Portfolio[]>('/portfolios')})
  const runs = useQuery({queryKey:['runs'],queryFn:()=>api<Run[]>('/runs')})
  return <>
    <PageHeader crumb="RISQ / МОДУЛЬ КАЛЬКУЛЯТОРА" title="Калькулятор денежных потоков"
      description="Rust cfgen · реальные денежные потоки кредитных и депозитных сделок · оценка NPV"/>
    <div className="risq-hero">
      <div className="flex gap-4 items-start"><Calculator size={34} className="text-lime shrink-0"/>
        <div><h2 className="text-xl font-bold">Расчёты по портфелю</h2>
          <p className="text-muted text-sm mt-2">Калькулятор формирует графики платежей из синтетических сделок. NPV вычисляет аналитический backend на основе кривых QuantumTeam. Для FLOAT требуется загруженная история CBKEY1M.</p>
        </div></div>
      <div className="risq-quick">
        <Link to="/generator">Генерировать сделки →</Link>
        <Link to="/portfolios">Открыть портфель →</Link>
        <Link to="/integrations?tab=sources">Импорт ставок →</Link>
        <Link to="/integrations?tab=logs">Сверки и журнал →</Link>
      </div>
    </div>
    <div className="grid grid-cols-1 xl:grid-cols-2 gap-5 mt-6">
      <Card><CardHeader title="Синтетические портфели" side={<BriefcaseBusiness size={20} className="text-lime"/>}/>
        {portfolios.error && <ErrorState message={(portfolios.error as Error).message}/>}
        {!portfolios.data?.length && !portfolios.isLoading && <EmptyState icon={Layers3} title="Портфелей пока нет" text="Создайте первый портфель в генераторе"/>}
        {portfolios.data?.slice(0,8).map(p=><Link key={p.id} to={`/portfolios/${p.id}`}
          className="flex justify-between items-center border-b border-border py-3 gap-3 hover:text-lime">
          <span><b>{p.name}</b><small className="text-muted block">{p.version?.deal_count ?? '—'} сделок · {formatDate(p.version?.valuation_date)}</small></span>
          <ArrowRight size={17}/></Link>)}
      </Card>
      <Card><CardHeader title="Последние запуски" side={<Activity size={20} className="text-lime"/>}/>
        {runs.error && <ErrorState message={(runs.error as Error).message}/>}
        {!runs.data?.length && !runs.isLoading && <p className="text-muted text-sm">Нет выполненных расчётов</p>}
        {runs.data?.slice(0,8).map(r=><div key={r.run_id} className="flex items-center justify-between border-b border-border py-3 gap-2">
          <span className="text-sm">{r.type}<small className="block text-faint">{r.run_id.slice(0,12)} · {r.stage}</small></span>
          <Badge tone="outline">{r.status}</Badge></div>)}
      </Card>
    </div>
    <div className="mt-6 flex gap-2 items-center text-xs text-muted"><FileCheck2 size={16}/>
      Подробная таблица сделок, графики CF, проверка эталонов и дисконты доступны в разделе «Портфель».
    </div>
  </>
}
