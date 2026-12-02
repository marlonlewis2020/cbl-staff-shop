const accessFilters=document.getElementById('accessfilters');
const accessSearch=document.getElementById('accesssearch'),accessRole=document.getElementById('accessrole'),accessStatus=document.getElementById('accessstatus'),accessEmployee=document.getElementById('accessemployee');
const accessRows=[...document.querySelectorAll('#accessrows tr')],accessCount=document.getElementById('accesscount');
function filterEmployees(){
 const query=accessSearch.value.trim().toLocaleLowerCase();let visible=0;
 for(const row of accessRows){
  const {name,email,role,status,subject}=row.dataset;
  const matches=(!query||name.toLocaleLowerCase().includes(query)||email.toLocaleLowerCase().includes(query))&&(!accessRole.value||role===accessRole.value)&&(!accessStatus.value||status===accessStatus.value)&&(!accessEmployee.value||subject===accessEmployee.value);
  row.hidden=!matches;if(matches)visible++;
 }
 accessCount.textContent=visible===0?'No employees match these filters.':`${visible} of ${accessRows.length} employee${accessRows.length===1?'':'s'} shown`;
}
accessSearch.addEventListener('input',filterEmployees);
for(const select of [accessRole,accessStatus,accessEmployee])select.addEventListener('change',filterEmployees);
document.getElementById('accessclear').onclick=()=>{accessSearch.value='';accessRole.value='';accessStatus.value='';accessEmployee.value='';filterEmployees();accessSearch.focus()};
accessFilters.hidden=false;filterEmployees();
