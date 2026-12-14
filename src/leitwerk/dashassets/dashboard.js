(function(){
var tabs=document.querySelectorAll('.tab'),panels=document.querySelectorAll('.panel');
function pick(){
  var parts=(location.hash||'').replace('#','').split('/'),id=parts[0]||'overview';
  if(!document.getElementById('p-'+id)) id='overview';
  tabs.forEach(function(t){t.classList.toggle('on',t.dataset.tab===id)});
  panels.forEach(function(p){p.classList.toggle('on',p.id==='p-'+id)});
  var target=id==='milestones'&&parts[1]?document.getElementById('ms-'+parts[1]):null;
  if(target){target.open=true;target.scrollIntoView({block:'start'})}
}
document.addEventListener('click',function(e){
  var row=e.target.closest('.msrow[data-go]');
  if(row&&!e.target.closest('a'))location.hash=row.dataset.go;
});
document.addEventListener('keydown',function(e){
  var row=e.target.closest&&e.target.closest('.msrow[data-go]');
  if(row&&e.key==='Enter')location.hash=row.dataset.go;
});
window.addEventListener('hashchange',pick);pick();
function counts(){
  var on={};document.querySelectorAll('.chips input').forEach(function(i){on[i.dataset.kind]=i.checked});
  var total=0,shown=0;
  document.querySelectorAll('#p-milestones details.card').forEach(function(c){
    var ok=on[c.dataset.kind]!==false;c.style.display=ok?'':'none';total++;if(ok)shown++});
  document.querySelectorAll('#p-milestones .col').forEach(function(col){
    var n=0;col.querySelectorAll('details.card').forEach(function(c){if(c.style.display!=='none')n++});
    var em=col.querySelector('h4 em');if(em)em.textContent=n});
  var label=document.getElementById('kind-n');if(label)label.textContent=shown+' of '+total+' cards shown';
}
document.addEventListener('change',function(e){if(e.target.closest('.chips'))counts()});
document.addEventListener('click',function(e){
  var cb=e.target.closest('.chev-btn');
  if(cb){var d=cb.closest('details');if(d)d.open=!d.open;e.preventDefault();return}
  var b=e.target.closest('[data-act]');if(!b)return;
  var act=b.dataset.act,seg=b.parentNode,panel=b.closest('.panel');
  if(act==='cards-compact'||act==='cards-full'){
    document.querySelectorAll('details.card').forEach(function(d){d.open=(act==='cards-full')});
  }
  if(act==='ms-open'||act==='ms-close'){
    panel.querySelectorAll('details.ms').forEach(function(d){d.open=(act==='ms-open')});
  }
  if(act==='hl-open'||act==='hl-close'){
    document.querySelectorAll('details.hl').forEach(function(d){d.open=(act==='hl-open')});
  }
  if(act==='range'){
    panel.querySelectorAll('.rng').forEach(function(r){r.classList.toggle('on',r.dataset.range===b.dataset.v)});
  }
  if(act==='metric'){
    panel.querySelectorAll('.mset').forEach(function(r){r.classList.toggle('on',r.dataset.metric===b.dataset.v)});
  }
  seg.querySelectorAll('button').forEach(function(x){x.classList.toggle('on',x===b)});
});
})();
(function(){
var card=document.getElementById('hcard');
var COL={open:'Open',progress:'In progress',review:'In review',done:'Done',blocked:'Blocked'};
var TINT={open:'background:#eef1f5;color:#475569',progress:'background:#fdf3e1;color:#92500a',review:'background:#f1eafe;color:#5b21b6',done:'background:#e6f6ec;color:#116b34',blocked:'background:#fdeaea;color:#b01c1c'};
function esc(s){return String(s).replace(/[&<>"]/g,function(c){return{'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]})}
function clear(svg){svg.classList.remove('hov');svg.querySelectorAll('.hlp').forEach(function(e){e.classList.remove('hlp')});card.style.display='none'}
function follow(svg,id){
  var E=[].slice.call(svg.querySelectorAll('.eg')),set={};set[id]=1;
  [['a','b'],['b','a']].forEach(function(d){var front=[id],seen={};seen[id]=1;
    while(front.length){var n=front.pop();E.forEach(function(e){if(e.dataset[d[0]]===n&&!seen[e.dataset[d[1]]]){seen[e.dataset[d[1]]]=1;set[e.dataset[d[1]]]=1;front.push(e.dataset[d[1]])}})}});
  svg.classList.add('hov');
  svg.querySelectorAll('.nd').forEach(function(n){if(set[n.dataset.id])n.classList.add('hlp')});
  E.forEach(function(e){if(set[e.dataset.a]&&set[e.dataset.b])e.classList.add('hlp')});
}
function show(node,x,y){
  var d=JSON.parse(node.dataset.info),st=d.state;
  card.innerHTML='<div><span class="hc-id">'+esc(d.id)+'</span> <span class="hc-s" style="'+TINT[st]+'">'+COL[st]+'</span> <span class="muted tiny">'+esc(d.kind)+'</span></div><div class="hc-t">'+esc(d.title)+'</div>'+
   (d.ms?'<div class="hc-r">Milestone <b>'+esc(d.ms)+'</b></div>':'')+(d.prs?'<div class="hc-r">Pull requests <b>'+esc(d.prs)+'</b></div>':'')+
   '<div class="hc-l">'+d.links.map(function(l){return'<span>'+esc(l[0])+'</span>'}).join('')+'</div>';
  card.style.display='block';
  var h=card.offsetHeight;card.style.left=Math.min(x+16,innerWidth-370)+'px';card.style.top=Math.min(y+16,innerHeight-h-10)+'px';
}
document.addEventListener('mouseover',function(e){var n=e.target.closest&&e.target.closest('.nd');if(!n)return;var svg=n.closest('svg');clear(svg);follow(svg,n.dataset.id);show(n,e.clientX,e.clientY)});
document.addEventListener('mousemove',function(e){if(card&&card.style.display==='block'){card.style.left=Math.min(e.clientX+16,innerWidth-370)+'px';card.style.top=Math.min(e.clientY+16,innerHeight-card.offsetHeight-10)+'px'}});
document.addEventListener('mouseout',function(e){var n=e.target.closest&&e.target.closest('.nd');if(n)clear(n.closest('svg'))});
var fm=document.getElementById('f-ms'),fs=document.getElementById('f-st'),fq=document.getElementById('f-q'),fn=document.getElementById('f-n');
function apply(){
  if(!fm)return;var m=fm.value,s=fs.value,q=fq.value.trim().toLowerCase(),shown=0,all=0;
  document.querySelectorAll('details.hl').forEach(function(d){
    all++;var any=false;
    d.querySelectorAll('.nd').forEach(function(n){
      var isH=n.dataset.id.indexOf('HLR')===0,isW=n.dataset.id.indexOf('WI-')===0,ok=true;
      if(m!=='all'&&!isH)ok=ok&&(n.dataset.ms.split('|').indexOf(m)>=0);
      var st=n.dataset.state;
      if(s==='notdone')ok=ok&&st!=='done';else if(s!=='all')ok=ok&&st===s;
      if(q)ok=ok&&n.dataset.q.indexOf(q)>=0;
      n.classList.toggle('nomatch',!ok);
      if(ok&&!isH&&!isW)any=true;
    });
    var plain=(m==='all'&&s==='all'&&!q);
    d.style.display=(any||plain)?'':'none';if(any||plain)shown++;
    if((q||m!=='all'||s!=='all')&&any)d.open=true;
  });
  fn.textContent=shown+' of '+all+' HLRs shown';
}
[fm,fs].forEach(function(x){if(x)x.addEventListener('change',apply)});if(fq)fq.addEventListener('input',apply);
})();
