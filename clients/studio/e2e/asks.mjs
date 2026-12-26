// Says yes to every confirmation window, as `page.on('dialog', d => d.accept())` does for the browser's own.
const accept = () => {
  new MutationObserver(() => document.querySelector('#uiask[open] [value=yes]')?.click()).observe(document, { childList: true, subtree: true, attributes: true, attributeFilter: ['open'] })
}
export const acceptAsks = async page => { await page.addInitScript(accept); await page.evaluate(accept).catch(() => {}) }
