function setupTableSearch(tableId,inputId,emptyId,onChange=()=>{},filter=null){
  const rows=[...document.querySelectorAll('#'+tableId+' [data-search-row]')];
  const input=document.getElementById(inputId),empty=document.getElementById(emptyId);
  const update=()=>{
    const query=input.value.trim().toLocaleLowerCase();
    rows.forEach(row=>{row.hidden=!(row.textContent+' '+(row.dataset.searchExtra||'')).toLocaleLowerCase().includes(query)||(filter&&filter.value!=='all'&&row.dataset.source!==filter.value)});
    empty.hidden=rows.some(row=>!row.hidden);
    onChange();
  };
  input.addEventListener('input',update);
  if(filter)filter.addEventListener('change',update);
  update();
}
setupTableSearch('report-reviews','review-search','review-search-empty');

const bulkOrderForm=document.getElementById('bulk-order-actions');
if(bulkOrderForm){
  const updateOrderRows=limitTableRows(document.querySelector('#report-orders tbody'),'tr[data-search-row]',3,32);
  const boxes=[...document.querySelectorAll('#report-orders [data-select-order]')];
  const selectAll=document.getElementById('select-all-orders');
  const count=document.getElementById('bulk-order-count');
  const approve=bulkOrderForm.querySelector('[value="approve"]');
  const remove=bulkOrderForm.querySelector('[value="delete"]');
  const selected=()=>boxes.filter(box=>box.checked);
  const visible=()=>boxes.filter(box=>!box.closest('tr').hidden);
  const updateSelection=()=>{
    const orders=selected(),shown=visible(),pending=orders.filter(box=>box.dataset.pending==='true');
    count.textContent=orders.length+' of '+shown.length+' visible active orders selected; '+pending.length+' awaiting approval.';
    selectAll.disabled=!shown.length;
    selectAll.checked=!!shown.length&&orders.length===shown.length;
    selectAll.indeterminate=orders.length>0&&orders.length<shown.length;
    approve.disabled=!pending.length;remove.disabled=!orders.length;
  };
  selectAll.onchange=()=>{visible().forEach(box=>{box.checked=selectAll.checked});updateSelection()};
  boxes.forEach(box=>box.onchange=updateSelection);
  bulkOrderForm.addEventListener('submit',async event=>{
    event.preventDefault();
    const action=event.submitter?.value;
    if(action!=='approve'&&action!=='delete')return;
    const orders=selected().filter(box=>action==='delete'||box.dataset.pending==='true');
    if(!orders.length)return;
    const message=action==='approve'?'Approve '+orders.length+' pending order(s) with unchanged quantities and queue their final invoices?':'Delete '+orders.length+' order(s)? History is retained. Payments, payroll, collections and SharePoint entries are not reversed; processed orders require reconciliation.';
    if(!confirm(message))return;
    const fields=bulkOrderForm.querySelector('fieldset');
    fields.disabled=true;selectAll.disabled=true;boxes.forEach(box=>{box.disabled=true});
    try{
      await api('/admin/reports/orders/bulk'+location.search,{
        action,reason:bulkOrderForm.elements.reason.value,
        orders:orders.map(box=>({id:box.dataset.selectOrder,version:Number(box.dataset.version)}))
      },{button:event.submitter,label:action==='approve'?'Approving selected orders…':'Deleting selected orders…',
        success:result=>({message:result.count+' order(s) '+(action==='approve'?'approved. Final invoice emails queued where enabled.':'deleted.')+(result.reconciliation_count?' '+result.reconciliation_count+' require admin reconciliation.':''),type:result.reconciliation_count?'warning':'success'}),persist:true});
      location.reload();
    }catch(error){error.message='Batch not confirmed. Refresh before retrying. '+error.message;showActionError(error)}
    finally{fields.disabled=false;boxes.forEach(box=>{box.disabled=false});updateSelection()}
  });
  setupTableSearch('report-orders','order-search','order-search-empty',()=>{
    boxes.forEach(box=>{if(box.closest('tr').hidden)box.checked=false});
    updateSelection();
    updateOrderRows();
  },document.getElementById('order-source'));
}

document.querySelectorAll('[data-cod]').forEach(button=>button.onclick=async()=>{
  const reference=prompt('COD payment receipt reference:');if(!reference)return;
  try{await api('/admin/orders/'+encodeURIComponent(button.dataset.cod),{cod_payment_received:true,payment_reference:reference},{button});location.reload()}catch(error){showActionError(error)}
});
document.querySelectorAll('[data-resend-request]').forEach(button=>button.onclick=async()=>{
  try{
    await api('/admin/order-requests/'+encodeURIComponent(button.dataset.resendRequest)+'/resend',{},{
      button,success:result=>({message:result.email_status==='sent'?'Employee verification email sent.':'Verification email failed. Check the delivery status and retry.',type:result.email_status==='sent'?'success':'warning'}),persist:true
    });
    location.reload();
  }catch(error){showActionError(error)}
});
document.querySelectorAll('[data-cancel-request]').forEach(button=>button.onclick=async()=>{
  const reason=prompt('Reason for cancelling this purchase request:');
  if(reason===null)return;
  if(!reason.trim()){showActionError(Error('Enter a cancellation reason.'));return}
  if(!confirm('Cancel this request? The employee will no longer be able to approve it.'))return;
  try{
    await api('/admin/order-requests/'+encodeURIComponent(button.dataset.cancelRequest)+'/cancel',{reason},{button,success:'Purchase request cancelled.',persist:true});
    location.reload();
  }catch(error){showActionError(error)}
});
document.querySelectorAll('[data-confirm]').forEach(button=>button.onclick=async()=>{
  const reference=prompt('Signed pickup sheet reference (e.g. sale, sheet and row):');if(!reference)return;
  try{await api('/admin/orders/'+encodeURIComponent(button.dataset.confirm),{confirm_pickup:true,collection_signature_reference:reference},{button});location.reload()}catch(error){showActionError(error)}
});
document.querySelectorAll('[data-official]').forEach(button=>button.onclick=async()=>{
  const pc=prompt('P&C officer:');if(pc===null)return;
  const csr=prompt('Customer service representative:');if(csr===null)return;
  const so=prompt('Sales order number:');if(so===null)return;
  try{await api('/admin/orders/'+encodeURIComponent(button.dataset.official),{pc_officer:pc,customer_service_representative:csr,sales_order_number:so},{button});location.reload()}catch(error){showActionError(error)}
});

document.querySelectorAll('[data-payroll-order]').forEach(form=>form.addEventListener('submit',async event=>{
  event.preventDefault();
  const fields=new FormData(form),parts=String(fields.get('amount')).split('.');
  const amount=Number(parts[0])*100+Number((parts[1]||'').padEnd(2,'0'));
  try{
    await api('/admin/orders/'+encodeURIComponent(form.dataset.payrollOrder)+'/payroll-payments',{
      action:'record',amount_cents:amount,date:fields.get('date'),reference:fields.get('reference')
    },{button:event.submitter,success:'Payroll deduction recorded.',persist:true});
    location.reload();
  }catch(error){showActionError(error)}
}));
document.querySelectorAll('[data-void-payment]').forEach(button=>button.onclick=async()=>{
  const reason=prompt('Reason this payroll entry is incorrect:');if(reason===null)return;
  try{
    await api('/admin/orders/'+encodeURIComponent(button.dataset.voidPayment)+'/payroll-payments',{
      action:'void',payment_id:button.dataset.paymentId,reason
    },{button,success:'Incorrect payroll entry voided.',persist:true});
    location.reload();
  }catch(error){showActionError(error)}
});
document.getElementById('popular-group').addEventListener('change',event=>{
  document.querySelectorAll('[data-popular]').forEach(table=>{table.hidden=table.dataset.popular!==event.target.value});
});

function bindDashboardTooltip(target,tooltip,container,detail){
  const show=()=>{
    tooltip.textContent=detail;tooltip.hidden=false;
    const bounds=target.getBoundingClientRect(),parent=container.getBoundingClientRect();
    const centre=bounds.left-parent.left+bounds.width/2;
    tooltip.style.left=Math.max(0,Math.min(centre-tooltip.offsetWidth/2,container.clientWidth-tooltip.offsetWidth))+'px';
    const above=bounds.top-parent.top-tooltip.offsetHeight-8;
    tooltip.style.top=(above>=0?above:bounds.bottom-parent.top+8)+'px';
  };
  target.addEventListener('pointerenter',event=>{if(event.pointerType==='mouse')show()});
  target.addEventListener('pointerleave',event=>{if(event.pointerType==='mouse'&&document.activeElement!==target)tooltip.hidden=true});
  target.addEventListener('focus',show);
  target.addEventListener('blur',()=>{tooltip.hidden=true});
  target.addEventListener('click',show);
  target.addEventListener('keydown',event=>{
    if(event.key==='Enter'||event.key===' '){event.preventDefault();show()}
    if(event.key==='Escape')tooltip.hidden=true;
  });
  document.addEventListener('pointerdown',event=>{if(!target.contains(event.target)&&document.activeElement!==target)tooltip.hidden=true});
}
const mapTooltip=document.getElementById('map-tooltip'),mapContainer=document.querySelector('.dashboard-map-wrap');
document.querySelectorAll('[data-map-detail]').forEach(marker=>bindDashboardTooltip(marker,mapTooltip,mapContainer,marker.dataset.mapDetail.replaceAll(' · ','\n')));
const locationMap=document.querySelector('.dashboard-map');
const locationRows=[...document.querySelectorAll('[data-location-row]')];
const locationMarkers=[...locationMap.querySelectorAll('[data-map-location]')];
const defaultMapView=locationMap.getAttribute('viewBox').split(/\s+/).map(Number);
const reducedMapMotion=window.matchMedia('(prefers-reduced-motion: reduce)');
let selectedLocation=null,mapFrame=0,mapTarget=defaultMapView;
function animateMapView(target){
  cancelAnimationFrame(mapFrame);
  mapTarget=target;
  if(reducedMapMotion.matches){locationMap.setAttribute('viewBox',target.join(' '));mapFrame=0;return}
  const view=locationMap.viewBox.baseVal;
  const start=[view.x,view.y,view.width,view.height],started=performance.now();
  const update=now=>{
    const progress=Math.max(0,Math.min((now-started)/500,1)),eased=progress*progress*(3-2*progress);
    locationMap.setAttribute('viewBox',start.map((value,i)=>value+(target[i]-value)*eased).join(' '));
    if(progress<1)mapFrame=requestAnimationFrame(update);
    else{locationMap.setAttribute('viewBox',target.join(' '));mapFrame=0}
  };
  mapFrame=requestAnimationFrame(update);
}
reducedMapMotion.addEventListener('change',()=>{
  if(reducedMapMotion.matches&&mapFrame){cancelAnimationFrame(mapFrame);mapFrame=0;locationMap.setAttribute('viewBox',mapTarget.join(' '))}
});
locationRows.forEach(row=>row.addEventListener('click',()=>{
  const selected=selectedLocation===row.dataset.locationRow?null:row.dataset.locationRow;
  selectedLocation=selected;
  locationRows.forEach(item=>{
    const active=item.dataset.locationRow===selected;
    item.classList.toggle('is-selected',active);
    item.querySelector('button').setAttribute('aria-pressed',String(active));
  });
  locationMarkers.forEach(marker=>marker.classList.toggle('is-selected',marker.dataset.mapLocation===selected));
  locationMap.classList.toggle('has-selection',selected!==null);
  mapTooltip.hidden=true;
  if(selected===null){animateMapView(defaultMapView);return}
  const marker=locationMarkers.find(item=>item.dataset.mapLocation===selected);
  const circle=marker.querySelector('circle');
  const x=Number(circle.getAttribute('cx')),y=Number(circle.getAttribute('cy'));
  animateMapView([x-135,y-57.5,270,115]);
  if(window.matchMedia('(max-width: 760px)').matches)mapContainer.scrollIntoView({block:'nearest',behavior:'auto'});
}));

const chartData=JSON.parse(document.getElementById('dashboard-chart-data').textContent);
const chart=document.getElementById('department-chart');
if(chart){
  const ns='http://www.w3.org/2000/svg',months=chartData.monthly,departments=chartData.departments;
  const colors=['#236c4b','#b95e20','#315f9e','#8b4383','#927100','#33827e','#b34b58','#60627e'];
  const width=Math.max(680,months.length*55+160),height=290,left=145,right=20,top=20,bottom=45;
  chart.setAttribute('viewBox',`0 0 ${width} ${height}`);chart.style.minWidth=width+'px';
  const add=(name,attrs,text)=>{const el=document.createElementNS(ns,name);Object.entries(attrs).forEach(([key,value])=>el.setAttribute(key,value));if(text!==undefined)el.textContent=text;chart.append(el);return el};
  const max=Math.max(1,...months.map(month=>month.balances.reduce((sum,value)=>sum+value,0)));
  const x=index=>months.length===1?left+(width-left-right)/2:left+index*(width-left-right)/(months.length-1);
  const y=value=>height-bottom-(height-top-bottom)*value/max;
  for(let i=0;i<=4;i++){
    const value=max*i/4,position=y(value);
    add('line',{x1:left,y1:position,x2:width-right,y2:position,stroke:'#d7e3d6'});
    add('text',{x:left-8,y:position+4,'text-anchor':'end',fill:'#304d41','font-size':'10'},money(Math.round(value)));
  }
  const lower=months.map(()=>0);
  departments.forEach((department,index)=>{
    const upper=months.map((month,i)=>lower[i]+month.balances[index]);
    let points;
    if(months.length===1){
      points=[[x(0)-15,y(lower[0])],[x(0)-15,y(upper[0])],[x(0)+15,y(upper[0])],[x(0)+15,y(lower[0])]];
    }else points=upper.map((value,i)=>[x(i),y(value)]).concat(lower.map((value,i)=>[x(i),y(value)]).reverse());
    add('polygon',{points:points.map(point=>point.join(',')).join(' '),fill:colors[index%colors.length],'fill-opacity':'0.72',stroke:colors[index%colors.length],'stroke-width':'1.5'});
    upper.forEach((value,i)=>{lower[i]=value});
    const legend=document.createElement('span'),swatch=document.createElement('span');
    swatch.className='dashboard-swatch';swatch.style.backgroundColor=colors[index%colors.length];
    legend.append(swatch,document.createTextNode(department));document.getElementById('department-legend').append(legend);
  });
  const interval=Math.max(1,Math.ceil(months.length/12));
  months.forEach((month,i)=>{if(i%interval===0||i===months.length-1)add('text',{x:x(i),y:height-16,'text-anchor':'middle',fill:'#304d41','font-size':'10'},month.month)});
  months.forEach((month,i)=>{
    const detail=[month.month,...departments.map((name,index)=>name+': '+money(month.balances[index]))].join('\n');
    const total=month.balances.reduce((sum,value)=>sum+value,0);
    const point=add('circle',{cx:x(i),cy:y(total),r:6,fill:'#174a39',stroke:'white','stroke-width':2,tabindex:0,role:'button',class:'dashboard-chart-point','aria-label':detail});
    bindDashboardTooltip(point,document.getElementById('chart-tooltip'),document.querySelector('.dashboard-chart-wrap'),detail);
  });
}

const lateOrdersDialog=document.getElementById('late-orders-dialog');
if(lateOrdersDialog){
  const openButton=document.getElementById('late-orders-open');
  const saleSelect=document.getElementById('late-orders-sale');
  const sendButton=document.getElementById('send-late-orders');
  const status=document.getElementById('late-orders-status');
  const rows=[...document.querySelectorAll('[data-late-order]')];
  const configured=lateOrdersDialog.dataset.emailConfigured==='true';
  const updateLateOrders=()=>{
    const saleId=saleSelect.value,option=saleSelect.selectedOptions[0];
    rows.forEach(row=>{row.hidden=!!saleId&&row.dataset.saleId!==saleId});
    const jobStatus=option?.dataset.jobStatus||'';
    sendButton.disabled=!configured||!saleId||['queued','processing'].includes(jobStatus);
    sendButton.textContent=jobStatus==='queued'?'Email queued…':jobStatus==='processing'?'Email processing…':'Send queued orders for this sale';
  };
  openButton.addEventListener('click',()=>lateOrdersDialog.showModal());
  lateOrdersDialog.querySelector('[data-close-late-orders]').addEventListener('click',()=>lateOrdersDialog.close());
  saleSelect.addEventListener('change',updateLateOrders);
  sendButton.addEventListener('click',async()=>{
    const saleId=saleSelect.value;
    if(!saleId)return;
    sendButton.disabled=true;
    status.textContent='Queueing the order items for delivery…';
    try{
      const queued=await api('/admin/reports/late-orders/'+encodeURIComponent(saleId)+'/send',{},{
        button:sendButton,label:'Queueing sales-team email…',silent:true
      });
      status.textContent='Email queued. Waiting for the mail server to accept it…';
      const started=Date.now();
      while(Date.now()-started<10*60*1000){
        const job=await api('/admin/notifications/'+encodeURIComponent(queued.job_id),undefined,{silent:true});
        if(['completed','failed','partial','skipped'].includes(job.status)){
          if(job.status==='completed'&&job.sent){
            notify(`${job.order_count} order(s) sent to the sales team. The queue is updated.`, 'success',{persist:true});
          }else{
            notify(`Sales-team email was not sent (${job.error_code||job.status}). Orders remain in the queue.`, 'warning',{persist:true});
          }
          location.reload();
          return;
        }
        await new Promise(resolve=>setTimeout(resolve,2000));
      }
      notify('Email processing is taking longer than expected. The queue remains until delivery is confirmed.','warning',{persist:true});
      location.reload();
    }catch(error){
      status.textContent='Could not confirm the email status. Check notifications before retrying.';
      sendButton.disabled=false;
      showActionError(error);
    }
  });
  updateLateOrders();
}
