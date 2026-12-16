import { createContext, use } from 'react'
import type { ComponentProps } from 'react'

/** True where the workbench top bar already shows the page's title as its heading. */
export const titledContext = createContext(false)

/** A page's own title, left out where the top bar already shows it (it stays in panels and
 * on account pages outside the workbench). */
export function PageTitle(props: ComponentProps<'h1'>) {
  return use(titledContext) ? null : <h1 {...props} />
}

/** Whether the page's title is already on screen, for labelling its sections. */
export function useTitled() {
  return use(titledContext)
}
