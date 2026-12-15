import {useQuery} from '@tanstack/react-query'
import {Link} from 'react-router-dom'
import {Activity, ArrowRight, BriefcaseBusiness, Layers3, ListChecks, Sparkles, Upload} from 'lucide-react'
import {api, formatDate} from '../lib/api'
import {Badge, Card, CardHeader, EmptyState, ErrorState, PageHeader} from '../components/ui'

type Portfolio = {id:string;name:string;version?:{deal_count:number;valuation_date:string};last_run?:{status:string;type:string}}
type Run = {run_id:string;status:string;stage:string;type:string;valuation_date?:string}

export function RisqCalculatorPage() {
  const portfolios = useQuery({queryKey:['portfolios'],queryFn:()=>api<Portfolio[]>('/portfolios')})
  const runs = useQuery({queryKey:['runs'],queryFn:()=>api<Run[]>('/runs')})
  return <>
    <PageHeader crumb="Nosnitches" title="Калькулятор денежных потоков"
      description="Графики платежей по кредитам и депозитам. Для сделок с плавающей ставкой загрузите историю CBKEY1M."/>
    <nav className="risq-quick" aria-label="Действия с портфелем">
      <Link to="/generator"><Sparkles size={20} aria-hidden="true" /> Генерировать сделки <ArrowRight size={16} aria-hidden="true" /></Link>
      <Link to="/portfolios"><BriefcaseBusiness size={20} aria-hidden="true" /> Открыть портфель <ArrowRight size={16} aria-hidden="true" /></Link>
      <Link to="/integrations?tab=sources"><Upload size={20} aria-hidden="true" /> Импорт ставок <ArrowRight size={16} aria-hidden="true" /></Link>
      <Link to="/integrations?tab=logs"><ListChecks size={20} aria-hidden="true" /> Сверки и журнал <ArrowRight size={16} aria-hidden="true" /></Link>
    </nav>
    <div className="grid grid-cols-1 xl:grid-cols-2 gap-5 mt-6">
      <Card><CardHeader title="Синтетические портфели" side={<BriefcaseBusiness size={20} className="text-lime"/>}/>
        {portfolios.error && <ErrorState message={(portfolios.error as Error).message}/>}
        {!portfolios.data?.length && !portfolios.isLoading && !portfolios.error && <EmptyState icon={Layers3} title="Портфелей пока нет" text="Создайте первый портфель в генераторе"/>}
        {portfolios.data?.slice(0,8).map(p=><Link key={p.id} to={`/portfolios/${p.id}`}
          className="flex justify-between items-center border-b border-border py-3 gap-3 hover:text-lime">
          <span><b>{p.name}</b><small className="text-muted block">{p.version?.deal_count ?? '—'} сделок · {formatDate(p.version?.valuation_date)}</small></span>
          <ArrowRight size={17}/></Link>)}
      </Card>
      <Card><CardHeader title="Последние запуски" side={<Activity size={20} className="text-lime"/>}/>
        {runs.error && <ErrorState message={(runs.error as Error).message}/>}
        {!runs.data?.length && !runs.isLoading && !runs.error && <EmptyState icon={Activity} title="Расчётов пока нет" text="Откройте портфель, чтобы запустить расчёт"/>}
        {runs.data?.slice(0,8).map(r=><div key={r.run_id} className="flex items-center justify-between border-b border-border py-3 gap-2">
          <span className="text-sm">{r.type}<small className="block text-faint">{r.run_id.slice(0,12)} · {r.stage}</small></span>
          <Badge tone="outline">{r.status}</Badge></div>)}
      </Card>
    </div>
  </>
}
