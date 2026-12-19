(async()=>{
  const secret=location.hash.slice(1);
  history.replaceState(null,'',location.pathname);
  const output=document.querySelector('main');
  try{
    const response=await fetch(location.pathname,{method:'POST',redirect:'error',cache:'no-store',
      credentials:'omit',headers:{'X-Publication':'1',...(secret?{Authorization:'Bearer '+secret}:{})}});
    if(!response.ok)throw Error();
    const article=document.createElement('article');
    article.innerHTML=(await response.json()).html;
    document.title=article.querySelector('h1').textContent;
    output.replaceChildren(article);
  }catch{output.textContent='This publication is unavailable. Check the full link or ask the author for a new one.';}
})();
