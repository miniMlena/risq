import {useRef, useState, type SyntheticEvent} from 'react'
import {Link} from 'react-router-dom'
import {ExternalLink, Sparkles} from 'lucide-react'
import {Button} from '../components/ui'
import embeddedEditorStyle from './risq-embedded-editor.css?url'

export function RisqQuantumPage() {
  const assistant = useRef<{toggle: HTMLButtonElement; dialog: HTMLDialogElement} | null>(null)
  const assistantButton = useRef<HTMLButtonElement>(null)
  const [assistantReady, setAssistantReady] = useState(false)
  const [assistantOpen, setAssistantOpen] = useState(false)

  function prepareEditor({currentTarget}: SyntheticEvent<HTMLIFrameElement>) {
    const frameDocument = currentTarget.contentDocument
    const toggle = frameDocument?.querySelector<HTMLButtonElement>('#assistant-toggle')
    const dialog = frameDocument?.querySelector<HTMLDialogElement>('#assistant-dialog')
    assistant.current = toggle && dialog ? {toggle, dialog} : null
    setAssistantReady(assistant.current !== null)
    setAssistantOpen(false)
    if (!frameDocument) return

    const style = frameDocument.createElement('link')
    style.rel = 'stylesheet'
    style.href = new URL(embeddedEditorStyle, window.location.href).href
    frameDocument.head.append(style)

    if (toggle && dialog) {
      toggle.hidden = true
      dialog.addEventListener('close', () => {
        setAssistantOpen(false)
        assistantButton.current?.focus()
      })
    }
  }

  function openAssistant() {
    if (!assistant.current) return
    const {toggle, dialog} = assistant.current
    toggle.click()
    setAssistantOpen(dialog.open)
  }

  return <>
    <header className="mb-7 flex flex-wrap items-center justify-between gap-4">
      <h1 className="m-0 font-bold">Кривые доходности и сценарии</h1>
      <div className="flex flex-wrap items-center gap-2.5">
        <Link to="/curves" className="risq-link-button">Оценка стоимости</Link>
        <a href="/quantum/curves-ui.html" target="_blank" rel="noopener noreferrer" className="risq-link-button">
          Открыть отдельно <ExternalLink size={15} aria-hidden="true" />
        </a>
        <Button
          ref={assistantButton}
          type="button"
          variant="primary"
          aria-haspopup="dialog"
          aria-expanded={assistantOpen}
          disabled={!assistantReady}
          onClick={openAssistant}
        >
          <Sparkles size={16} aria-hidden="true" /> ИИ-помощник
        </Button>
      </div>
    </header>
    <iframe
      className="risq-frame"
      title="Кривые доходности и стресс-сценарии QuantumTeam"
      src="/quantum/curves-ui.html"
      onLoad={prepareEditor}
    />
  </>
}
