import { createContext, useContext, useId, type ButtonHTMLAttributes, type InputHTMLAttributes, type ReactNode, type Ref, type SelectHTMLAttributes } from 'react'
import { cn } from '../lib/format'

/** Ties the control in a Row to its label and detail, so a screen reader says both. */
const RowContext = createContext<{ id?: string; detailId?: string }>({})

function useRow<T extends { id?: string; 'aria-describedby'?: string }>(props: T): T {
  const row = useContext(RowContext)
  return { ...props, id: props.id ?? row.id, 'aria-describedby': props['aria-describedby'] ?? row.detailId }
}

/** Primary is the one next step in view; plain stands inside text and rows. */
export function Button({ variant = 'secondary', className, ref, ...props }: ButtonHTMLAttributes<HTMLButtonElement> & {
  variant?: 'primary' | 'secondary' | 'plain'
  ref?: Ref<HTMLButtonElement>
}): React.JSX.Element {
  return <button ref={ref} type="button" className={cn('button', `button--${variant}`, className)} {...props} />
}

/** The top of a view: what it shows at the left; what can be done at the right, the next step last. */
export function Toolbar({ title, subtitle, note, wrong, children }: { title: string; subtitle?: string; note?: string; /** The note says what isn't right. */ wrong?: boolean; children?: ReactNode }): React.JSX.Element {
  return (
    <header className="toolbar">
      <div className="toolbar-title"><h1>{title}</h1>{subtitle && <p title={subtitle}>{subtitle}</p>}</div>
      <p className={cn('toolbar-note', wrong && 'is-danger')} role="status">{note}</p>
      {children}
    </header>
  )
}

/** Rows that belong together, under their name and perhaps a few words about it. */
export function Group({ title, detail, className = '', children }: { title: string; detail?: string; className?: string; children: ReactNode }): React.JSX.Element {
  const id = useId()
  return <section className={`group ${className}`.trim()}><h2><span id={id}>{title}</span>{detail && <small>{detail}</small>}</h2><div className="rows" role="group" aria-labelledby={id}>{children}</div></section>
}

/** One line of a group: its name, a few words about it, and its value or control on the right edge. */
export function Row({ label, detail, wrong, control, children }: {
  label: string
  detail?: ReactNode
  /** Something isn't right: the detail says what, or without one the value. */
  wrong?: boolean
  /** The child is an input that the name belongs to. */
  control?: boolean
  children?: ReactNode
}): React.JSX.Element {
  const id = useId()
  const detailId = detail ? `${id}detail` : undefined
  return (
    <div className="row">
      <div className="row-text">
        {control ? <label htmlFor={id}>{label}</label> : <span>{label}</span>}
        {detail && <small id={detailId} className={wrong ? 'is-danger' : undefined} title={typeof detail === 'string' ? detail : undefined}>{detail}</small>}
      </div>
      <RowContext.Provider value={{ id, detailId }}><div className={cn('row-value', wrong && !detail && 'is-danger')}>{children}</div></RowContext.Provider>
    </div>
  )
}

export function Switch({ checked, disabled, onChange }: { checked: boolean; disabled?: boolean; onChange: (checked: boolean) => void }): React.JSX.Element {
  return <input type="checkbox" role="switch" className="switch" checked={checked} disabled={disabled}
    onChange={(event) => onChange(event.target.checked)} {...useRow({})} />
}

export function TextInput({ className, ...props }: InputHTMLAttributes<HTMLInputElement> & { ref?: Ref<HTMLInputElement> }): React.JSX.Element {
  return <input className={cn('input', className)} {...useRow(props)} />
}

export function Select({ className, ...props }: SelectHTMLAttributes<HTMLSelectElement>): React.JSX.Element {
  return <select className={cn('input select', className)} {...useRow(props)} />
}

export function Spinner(): React.JSX.Element {
  return <span className="spinner" aria-hidden="true" />
}
