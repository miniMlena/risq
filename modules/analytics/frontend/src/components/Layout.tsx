import { NavLink, Outlet } from 'react-router-dom'
import { Toaster } from 'sonner'
import { Activity, Briefcase, Calculator, ChartLine, ChartSpline, Database, LayoutDashboard, Sparkles } from 'lucide-react'
import { Topbar } from './layout/Topbar'

const navigation = [
  {to: '/overview', label: 'Обзор', icon: LayoutDashboard},
  {to: '/generator', label: 'Генератор сделок', icon: Sparkles},
  {to: '/calculator', label: 'Калькулятор', icon: Calculator},
  {to: '/portfolios', label: 'Портфели', icon: Briefcase},
  {to: '/curves', label: 'Оценка стоимости', icon: ChartLine},
  {to: '/quantum-editor', label: 'Кривые ставок', icon: ChartSpline},
  {to: '/analysis', label: 'Факторный анализ', icon: Activity},
  {to: '/integrations?tab=sources', label: 'Данные', icon: Database},
]

export function Layout() {
  return (
    <div className="risq-workspace">
      <a className="risq-skip-link" href="#workspace">К рабочей области</a>
      <header className="risq-header">
        <Topbar />
        <div className="risq-nav-row">
          <nav className="risq-container risq-nav" aria-label="Разделы Risq">
            {navigation.map(({to, label, icon: Icon}) => (
              <NavLink key={to} to={to}>
                <Icon size={17} strokeWidth={1.8} aria-hidden="true" />
                {label}
              </NavLink>
            ))}
          </nav>
        </div>
      </header>
      <main className="risq-container risq-main" id="workspace">
        <Outlet />
      </main>
      <Toaster
        position="top-right"
        theme="light"
        toastOptions={{
          style: {
            background: 'var(--color-card)',
            border: '1px solid var(--color-border)',
            color: 'var(--color-foreground)',
          },
        }}
      />
    </div>
  )
}
