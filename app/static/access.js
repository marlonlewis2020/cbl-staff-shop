const accessFilters=document.getElementById('accessfilters');
const accessSearch=document.getElementById('accesssearch'),accessRole=document.getElementById('accessrole'),accessStatus=document.getElementById('accessstatus'),accessEmployee=document.getElementById('accessemployee');
const accessRows=[...document.querySelectorAll('#accessrows tr')],accessCount=document.getElementById('accesscount');
const accessList=document.getElementById('accesslist');
function resizeAccessList(){
 const rows=accessRows.filter(row=>!row.hidden);
 accessList.style.maxHeight='';
 accessList.style.overflowY=rows.length>8?'scroll':'';
 if(rows.length<=8||!accessList.getClientRects().length)return;
 const style=getComputedStyle(accessList),border=parseFloat(style.borderTopWidth)+parseFloat(style.borderBottomWidth),padding=parseFloat(style.paddingTop)+parseFloat(style.paddingBottom);
 const scrollbar=accessList.offsetHeight-accessList.clientHeight-border,header=accessList.querySelector('thead').getBoundingClientRect().height;
 const heights=rows.map(row=>row.getBoundingClientRect().height);
 let shortest=Infinity;
 for(let i=0;i<=heights.length-8;i++)shortest=Math.min(shortest,heights.slice(i,i+8).reduce((sum,height)=>sum+height,0));
 accessList.style.maxHeight=(header+shortest+padding+border+scrollbar)+'px';
}
function filterEmployees(){
 const query=accessSearch.value.trim().toLocaleLowerCase();let visible=0;
 for(const row of accessRows){
  const {name,email,role,status,subject}=row.dataset;
  const matches=(!query||name.toLocaleLowerCase().includes(query)||email.toLocaleLowerCase().includes(query))&&(!accessRole.value||role===accessRole.value)&&(!accessStatus.value||status===accessStatus.value)&&(!accessEmployee.value||subject===accessEmployee.value);
  row.hidden=!matches;if(matches)visible++;
 }
 accessCount.textContent=visible===0?'No employees match these filters.':`${visible} of ${accessRows.length} employee${accessRows.length===1?'':'s'} shown`;
 accessList.scrollTop=0;resizeAccessList();
}
accessSearch.addEventListener('input',filterEmployees);
for(const select of [accessRole,accessStatus,accessEmployee])select.addEventListener('change',filterEmployees);
document.getElementById('accessclear').onclick=()=>{accessSearch.value='';accessRole.value='';accessStatus.value='';accessEmployee.value='';filterEmployees();accessSearch.focus()};
accessFilters.hidden=false;filterEmployees();
window.addEventListener('resize',resizeAccessList);
document.fonts.ready.then(resizeAccessList);
