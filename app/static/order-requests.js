const requestForm=document.getElementById('request-form'),requestSale=document.getElementById('request-sale'),requestLines=document.getElementById('request-lines');
const requestPayment=document.getElementById('request-payment'),requestLocation=document.getElementById('request-location');
const requestSales=JSON.parse(document.getElementById('request-sales').textContent),requestLocations=JSON.parse(document.getElementById('request-locations').textContent);
const requestReview=document.getElementById('request-review'),requestPreview=document.getElementById('request-preview'),requestSend=document.getElementById('request-send');
let requestProducts=[],requestQuote=null,requestPayload=null,requestReference=null,requestLoadVersion=0,requestEditVersion=0;
function invalidateRequest(){requestEditVersion++;requestQuote=null;requestReview.hidden=true;}
requestForm.addEventListener('input',invalidateRequest);
requestForm.addEventListener('change',invalidateRequest);
function addRequestLine(){
  const row=document.createElement('div');row.className='form-grid nested-fields';
  row.innerHTML='<label class="field span-two">Product<select data-product required><option value="">Choose product</option>'+requestProducts.map(p=>`<option value="${esc(p.sku)}">${esc(p.name)} · ${esc(p.sku)}</option>`).join('')+'</select></label><label class="field">Unit<select data-unit required></select></label><label class="field">Quantity<input data-quantity type="number" min="1" max="100" step="1" value="1" required></label><button type="button" class="secondary" data-remove>Remove product</button>';
  row.querySelector('[data-product]').onchange=event=>{
    const product=requestProducts.find(p=>p.sku===event.target.value);
    row.querySelector('[data-unit]').innerHTML=product?Object.entries(product.prices).map(([unit,price])=>`<option value="${esc(unit)}">${esc(unit)} · ${money(price)}</option>`).join(''):'';
  };
  row.querySelector('[data-remove]').onclick=()=>{row.remove();invalidateRequest();};
  requestLines.append(row);invalidateRequest();
}
document.getElementById('request-add').onclick=addRequestLine;
requestSale.onchange=async()=>{
  const version=++requestLoadVersion;invalidateRequest();requestProducts=[];requestLines.replaceChildren();requestPreview.disabled=true;
  document.getElementById('request-add').disabled=true;requestPayment.disabled=true;requestLocation.disabled=true;
  requestPayment.replaceChildren();requestLocation.replaceChildren();
  const sale=requestSales.find(s=>s.id===requestSale.value);
  if(!sale){document.getElementById('request-catalog-status').textContent='Select a sale to load available products.';return;}
  document.getElementById('request-catalog-status').textContent='Loading products…';
  const names={credit:'Salary deduction',cod:'COD - pay at collection'};
  const methods=(sale.payment_selection||'enforced')==='enforced'?[sale.enforced_payment_method||'credit']:sale.payment_methods||['credit'];
  requestPayment.innerHTML=methods.map(method=>`<option value="${esc(method)}">${esc(names[method])}</option>`).join('');
  requestLocation.innerHTML=requestLocations.filter(location=>!(sale.disabled_locations||[]).includes(location)).map(location=>`<option>${esc(location)}</option>`).join('');
  try{
    const products=await api('/admin/order-requests/catalog?sale_id='+encodeURIComponent(sale.id),undefined,{guard:()=>version===requestLoadVersion});
    if(version!==requestLoadVersion)return;requestProducts=products;
    requestPayment.disabled=false;requestLocation.disabled=false;
    requestPreview.disabled=!products.length||!requestLocation.options.length;
    document.getElementById('request-add').disabled=!products.length;
    document.getElementById('request-catalog-status').textContent=!products.length?'No products are available.':!requestLocation.options.length?'All collection locations are disabled.':'Choose products and review before sending.';
    if(products.length)addRequestLine();
  }catch(error){if(version===requestLoadVersion){document.getElementById('request-catalog-status').textContent=error.message;showActionError(error);}}
};
requestForm.onsubmit=async event=>{
  event.preventDefault();const version=requestEditVersion;
  const items=[...requestLines.children].map(row=>({sku:row.querySelector('[data-product]').value,uom:row.querySelector('[data-unit]').value,quantity:Number(row.querySelector('[data-quantity]').value)}));
  const payload={bamboo_id:document.getElementById('request-employee').value,sale_id:requestSale.value,payment_method:requestPayment.value,location:requestLocation.value,items};
  try{
    const proposal=await api('/admin/order-requests/quote',payload,{button:requestPreview,success:'Proposal ready. Check the recipient, items and terms.',guard:()=>version===requestEditVersion});
    if(version!==requestEditVersion)return;
    requestQuote=proposal;requestPayload=payload;requestReference=crypto.randomUUID();
    document.getElementById('request-summary').innerHTML=`<p><strong>${esc(proposal.employee.name)}</strong><br>${esc(proposal.employee.email)}<br>${esc(proposal.sale.name)} · ${esc(proposal.location)}</p>`+proposal.lines.map(line=>`<p>${line.quantity} ${esc(line.uom)} · ${esc(line.description)} <strong>${money(line.total_cents)}</strong></p>`).join('')+`<h3>${money(proposal.total_cents)}</h3><p>${esc(proposal.terms.authorization)}</p>`+proposal.terms.schedule.map(pay=>`<p>${esc(pay.month)} · ${money(pay.amount_cents)}</p>`).join('');
    requestReview.hidden=false;requestSend.disabled=false;requestReview.scrollIntoView({block:'start',behavior:'smooth'});
  }catch(error){showActionError(error);}
};
requestSend.onclick=async()=>{
  if(!requestQuote)return;
  const payload={...requestPayload,request_id:requestReference,quote_token:requestQuote.quote_token};
  try{
    const prepared=await api('/admin/order-requests',payload,{button:requestSend,success:result=>({message:result.email_status==='sent'?'Request saved and review email sent. Employee approval is still required.':'Request saved, but the review email was not sent. Retry from the dashboard.',type:result.email_status==='sent'?'success':'warning'}),persist:true});
    location.href='/admin/reports#request-'+encodeURIComponent(prepared.id);
  }catch(error){showActionError(error);}
};
