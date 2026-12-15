import {Link} from 'react-router-dom'
import type {SyntheticEvent} from 'react'
import {ExternalLink} from 'lucide-react'
import {PageHeader} from '../components/ui'
import embeddedEditorStyle from './risq-embedded-editor.css?url'

function styleEmbeddedEditor({currentTarget}: SyntheticEvent<HTMLIFrameElement>) {
  const document = currentTarget.contentDocument
  if (!document) return
  const style = document.createElement('link')
  style.rel = 'stylesheet'
  style.href = new URL(embeddedEditorStyle, window.location.href).href
  document.head.append(style)
}

export function RisqQuantumPage() {
  return <>
    <PageHeader
      crumb="QuantumTeam"
      title="Редактор кривых MOEX"
      description="Загружайте кривые доходности, сравнивайте сценарии и экспортируйте ставки."
      actions={
        <>
          <Link to="/curves" className="risq-link-button">Кривые и NPV</Link>
          <a href="/quantum/curves-ui.html" target="_blank" rel="noopener noreferrer" className="risq-link-button">
            Открыть отдельно <ExternalLink size={15} aria-hidden="true" />
          </a>
        </>
      }
    />
    <iframe
      className="risq-frame"
      title="Кривые доходности и стресс-сценарии QuantumTeam"
      src="/quantum/curves-ui.html"
      onLoad={styleEmbeddedEditor}
    />
  </>
}
