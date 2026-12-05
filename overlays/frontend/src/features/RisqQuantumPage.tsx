import {Link} from 'react-router-dom'
import {ExternalLink, Info} from 'lucide-react'
import {PageHeader} from '../components/ui'

export function RisqQuantumPage() {
 return <>
   <PageHeader crumb="RISQ / CURVE ENGINE" title="Редактор кривых MOEX"
     description="Исходные коэффициенты, история снимков, шесть стресс-сценариев, пользовательские сценарии и импорт CSV из QuantumTeam"/>
   <div className="flex flex-wrap justify-between gap-3 items-center mb-4">
     <p className="text-xs text-muted flex gap-2 items-center"><Info size={16}/>
       Этот раздел использует оригинальный интерфейс и API QuantumTeam без потери функциональности.</p>
     <div className="flex gap-3"><Link to="/curves" className="text-lime text-xs">Срочные кривые и NPV →</Link>
       <a href="/quantum/curves-ui.html" target="_blank" rel="noopener noreferrer" className="text-lime flex gap-1 text-xs items-center">Открыть отдельно <ExternalLink size={13}/></a></div>
   </div>
   <iframe className="risq-frame" title="QuantumTeam Curve Engine" src="/quantum/curves-ui.html"/>
 </>
}
