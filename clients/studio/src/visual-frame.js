// Runs only in the sandbox. The document has no API client or session data.
if (parent !== window) {
  const port = new MessageChannel()
  const main = document.querySelector('main')
  const resize = () => port.port1.postMessage({height:Math.ceil(main.getBoundingClientRect().height)})
  const sizes = new ResizeObserver(resize)
  function fail() {
    main.textContent = '图解暂时无法播放'
    resize()
  }
  port.port1.onmessage = ({data}) => {
    port.port1.onmessage = null
    try {
      const {spec,explanation,mode} = data
      if (!spec.components?.length || spec.components.length>80 || !spec.steps?.length || spec.steps.length>12) return fail()
      if (mode === 'thumb') {
        const svg = render(spec,{step:spec.steps.length-1,skin:spec.skin||'studio',reduced:true}).svg
        main.innerHTML = svg
        main.firstElementChild.style.cssText = 'display:block;width:100%;height:auto'
        return
      }
      document.querySelector('figcaption').childNodes[1].textContent = spec.title
      if (mode === 'sheet') {
        const panel = document.createElement('div')
        panel.className = 'panel'
        panel.style.display = 'block'
        const label = document.createElement('b')
        label.textContent = '分镜预览'
        panel.appendChild(label)
        const frames = document.createElement('div')
        frames.innerHTML = contactSheet(spec,{skin:spec.skin||'studio'})
        panel.appendChild(frames)
        // What the figure set out to show, so the pictures above can be held against it.
        const story = spec.story || {}
        const beats = Array.isArray(story.beats) ? story.beats.slice(0,12) : []
        const lines = [['讲什么',story.idea],['例子',story.example]].filter(l => l[1]).map(l => l[0]+' · '+l[1])
        lines.push(...beats.filter(Boolean).map((b,i) => '第 '+(i+1)+' 步 · '+[b.who,b.does].filter(Boolean).join(' ')+(b.change ? ' → '+b.change : '')))
        for (const text of lines) {
          const line = document.createElement('p')
          line.className = 'beat'
          line.textContent = text
          panel.appendChild(line)
        }
        const issues = inspectVisual(spec,explanation)
        for (const issue of issues.slice(0,12)) {
          const line = document.createElement('p')
          line.textContent = (issue.level==='error'?'需检查':'提示')+' · '+issue.message
          panel.appendChild(line)
        }
        main.appendChild(panel)
      }
      port.port1.canAsk = data.canAsk === true
      port.port1.canZoom = data.canZoom === true
      startPlayer(spec,explanation,port.port1)
      sizes.observe(main)
    } catch { fail() }
  }
  parent.postMessage({type:'mantle.visual.ready'},new URL(location.href).origin,[port.port2])
}
