() => {
  const doc = document.documentElement;
  const board = document.querySelector('.content') || document.body;
  const visible = el => {
    const r = el.getBoundingClientRect();
    return r.height && r.width && getComputedStyle(el).visibility !== 'hidden';
  };
  const elements = [...board.querySelectorAll('button,a[href],input,select,textarea,[role=button],[role=tab]')].filter(visible);
  const tag = el => el.localName + '.' + String(el.className).trim().replaceAll(' ', '.').slice(0, 52);
  const shots = {anonymous: [], overflow: [], obstructed: [], narrow: []};
  for (const el of elements) {
    const r = el.getBoundingClientRect();
    const key = tag(el);
    if (!el.innerText?.trim() && !el.getAttribute('aria-label') && !el.title &&
        !el.getAttribute('aria-labelledby') && !el.labels?.length &&
        !el.querySelector('img[alt],svg title,[aria-label]')) {
      shots.anonymous.push(key);
    }
    if (r.width < 24 || r.height < 24) shots.narrow.push(key);
    if (el.matches('a,button,[role=tab]') && el.clientWidth > 0 &&
        el.scrollWidth > el.clientWidth + 2 && getComputedStyle(el).textOverflow !== 'ellipsis')
      shots.overflow.push([key, el.scrollWidth-el.clientWidth]);
    const x=r.left+r.width/2, y=r.top+r.height/2;
    if (!el.disabled && getComputedStyle(el).pointerEvents !== 'none' && x>=0 && y>=0 &&
        x<innerWidth && y<innerHeight && !el.contains(document.elementFromPoint(x,y)))
      shots.obstructed.push([key, tag(document.elementFromPoint(x,y) || document.body)]);
  }
  const counts=Object.fromEntries(Object.entries(shots).map(([k,values])=>[k,values.length]));
  const examples=Object.fromEntries(Object.entries(shots).map(([k,values])=>[k,[...new Set(values.map(a=>JSON.stringify(a)))].slice(0,4).map(a=>JSON.parse(a))]));
  return {width:innerWidth,height:innerHeight,theme:doc.dataset.theme,
    pageOverflow:doc.scrollWidth-doc.clientWidth, boardOverflow:board.scrollWidth-board.clientWidth,
    controls:elements.length,bodyLength:board.innerText.length,
    crash:/页面没加载完整|页面渲染出错|这一页出错了/.test(document.body.innerText),
    ...counts, examples};
}
