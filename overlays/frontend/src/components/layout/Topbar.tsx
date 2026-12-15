import { useEffect, useState, type FormEvent } from 'react'
import { useQuery } from '@tanstack/react-query'
import { Link, useLocation, useNavigate } from 'react-router-dom'
import { Plus, Search, Settings2 } from 'lucide-react'
import { api } from '../../lib/api'
import { Select } from '../ui'
import logo from '../../assets/t1.png'

type IntegrationStatus = {nosnitches: {status: string}; quantum: {status: string}}

function StatusChip({name, status}: {name: string; status?: string}) {
  return (
    <span className="risq-status" data-status={status}>
      <span>{name}</span>
      <span>{status || 'Проверка'}</span>
    </span>
  )
}

export function Topbar() {
  const status = useQuery({queryKey: ['integration-status'], queryFn: () => api<IntegrationStatus>('/integrations/status'), retry: false})
  const portfolios = useQuery({queryKey: ['portfolios'], queryFn: () => api<{id: string; name: string}[]>('/portfolios')})
  const navigate = useNavigate()
  const location = useLocation()
  const [, , current] = location.pathname.split('/')
  const activePortfolio = location.pathname.startsWith('/portfolios/') ? current : ''
  const selected = portfolios.data?.find(portfolio => portfolio.id === activePortfolio) || portfolios.data?.[0]
  const [search, setSearch] = useState('')
  const [compact, setCompact] = useState(() => localStorage.getItem('npv-compact-tables') === 'true')

  useEffect(() => {
    document.documentElement.toggleAttribute('data-compact-tables', compact)
    localStorage.setItem('npv-compact-tables', String(compact))
  }, [compact])

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (selected) navigate(`/portfolios/${selected.id}?${new URLSearchParams({search: search.trim()})}`)
  }

  return (
    <div className="risq-container risq-topbar">
      <Link to="/overview" className="risq-brand">
        <img src={logo} alt="Т1" width="540" height="224" />
        <span>Risq</span>
      </Link>
      <div className="risq-topbar-actions">
        <div className="risq-integrations">
          <StatusChip name="QuantumTeam" status={status.data?.quantum.status} />
          <StatusChip name="nosnitches" status={status.data?.nosnitches.status} />
        </div>
        {selected ? (
          <>
            <Select aria-label="Открыть портфель" className="risq-portfolio-select" value={activePortfolio || ''} onChange={event => navigate(`/portfolios/${event.target.value}`)}>
              <option value="" disabled>Открыть портфель</option>
              {portfolios.data?.map(portfolio => <option value={portfolio.id} key={portfolio.id}>{portfolio.name}</option>)}
            </Select>
            <form onSubmit={submit} className="risq-search">
              <input aria-label="Поиск сделки в портфеле" placeholder="Поиск сделки…" value={search} onChange={event => setSearch(event.target.value)} />
              <button type="submit" aria-label="Найти сделку"><Search size={16} aria-hidden="true" /></button>
            </form>
          </>
        ) : (
          <Link className="risq-link-button" to="/generator"><Plus size={16} aria-hidden="true" /> Портфель</Link>
        )}
        <details className="risq-settings">
          <summary aria-label="Настройки отображения"><Settings2 size={18} aria-hidden="true" /></summary>
          <div className="risq-settings-panel">
            <label>
              <input type="checkbox" checked={compact} onChange={event => setCompact(event.target.checked)} />
              Компактные таблицы
            </label>
          </div>
        </details>
      </div>
    </div>
  )
}
