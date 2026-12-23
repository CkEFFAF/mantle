const sensitive = 'input,textarea,select,[contenteditable],pre,code,[role=textbox],[data-private-view],[data-private],iframe,canvas,video,audio'

export function textAvailable(node: Element) {
  return node instanceof HTMLElement && !node.closest(sensitive) && !node.querySelector(sensitive)
}

export function visibleText(node: Element) {
  if (!textAvailable(node) || !(node instanceof HTMLElement)) return ''
  return node.innerText.trim().slice(0, 1800)
}

export function targetAt(x: number, y: number) {
  const item = document.elementsFromPoint(x, y).find(node => !node.closest('[data-picker]'))
  if (!item?.closest('[data-mantle-workspace]')) return null
  return item.closest('button, a, [role=button]') ?? item
}

export function describeTarget(node: Element) {
  const path = []
  for (let el: Element | null = node; el && !el.hasAttribute('data-mantle-workspace'); el = el.parentElement) {
    const siblings: Element[] = el.parentElement ? Array.from(el.parentElement.children) : []
    const same = siblings.filter(item => item.localName === el?.localName)
    path.unshift(el.localName + (same.length > 1 ? ':nth-of-type(' + (same.indexOf(el) + 1) + ')' : ''))
  }
  const css = getComputedStyle(node)
  const rect = node.getBoundingClientRect()
  return {
    selector: ['[data-mantle-workspace]', ...path].join(' > '),
    bounds: [rect.left, rect.top, rect.width, rect.height].map(value => Math.round(value)).join(', ') + ' px',
    style: ['display', 'color', 'background-color', 'font-size', 'font-weight', 'padding', 'gap', 'border-radius']
      .map(key => key + ': ' + css.getPropertyValue(key)).join('; '),
    box: { left: rect.left, top: rect.top, width: rect.width, height: rect.height },
  }
}
