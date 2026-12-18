"""Approval and pickup-shortage changes operate on saved order prices and versions."""
from copy import deepcopy
import json
import uuid

from flask import abort, jsonify, render_template, request

from .database import connect
from .domain import now, requires_validation


def operational(order):
    return not order.get('deleted_at') and not requires_validation(order) and (
        not order.get('workflow_version') or order.get('approval_state') == 'approved')


def counts_toward_limit(order):
    if order.get('deletion_requires_reconciliation') or order.get('reconciliation_required'):
        return True
    return not order.get('deleted_at') and order.get('approval_state') != 'cancelled'


def initialize_order(order):
    order.update(workflow_version=1, order_version=1, approval_state='pending',
                 original_lines=deepcopy(order['lines']),
                 authorized_payments=deepcopy(order['payments']),
                 original_total_cents=order['total_cents'], discrepancies=[])
    for line in order['lines']:
        line['line_id'] = str(uuid.uuid4())
    order['original_lines'] = deepcopy(order['lines'])


def require_version(order, data):
    if type(data.get('version')) is not int or data['version'] != order.get('order_version', 0):
        abort(409, description='This order changed. Refresh and review it before saving.')


def reason_from(data):
    reason = data.get('reason')
    if not isinstance(reason, str) or not reason.strip() or len(reason) > 500:
        abort(400, description='Enter a reason of at most 500 characters.')
    return reason.strip()


def reduce_schedule(order, total):
    original = order['payments']
    if order.get('payment_method') == 'cod':
        payments = []
    else:
        authorized_total = sum(p['amount_cents'] for p in original)
        if authorized_total <= 0 or total > authorized_total:
            abort(409, description='The saved payment authorization cannot cover this adjustment.')
        amounts = [p['amount_cents'] * total // authorized_total for p in original]
        extra = total - sum(amounts)
        for index, payment in enumerate(original):
            if extra and amounts[index] < payment['amount_cents']:
                amounts[index] += 1
                extra -= 1
        payments = [dict(p, amount_cents=amount) for p, amount in zip(original, amounts)]
    order['payments'] = payments
    order['payment_terms'] = dict(order.get('payment_terms', {}), schedule=deepcopy(payments),
                                  credit_months=len(payments))
    order['subtotal_cents'] = order['total_cents'] = total


def apply_quantities(order, entries):
    if not isinstance(entries, list) or len(entries) != len(order['lines']):
        abort(400, description='Supply a quantity for each current order line.')
    quantities = {}
    for entry in entries:
        if not isinstance(entry, dict) or not isinstance(entry.get('line_id'), str):
            abort(400, description='Choose valid order lines.')
        key = entry['line_id']
        quantity = entry.get('quantity')
        if key in quantities or type(quantity) is not int or quantity < 0:
            abort(400, description='Enter nonnegative whole quantities without duplicate lines.')
        quantities[key] = quantity
    if set(quantities) != {line['line_id'] for line in order['lines']}:
        abort(400, description='Only existing order lines may be changed.')
    result = []
    for line in order['lines']:
        quantity = quantities[line['line_id']]
        if quantity > line['quantity']:
            abort(400, description='Quantities may only be reduced. Products and prices cannot be changed.')
        if quantity:
            result.append(dict(line, quantity=quantity, total_cents=quantity * line['unit_price_cents']))
    order['lines'] = result
    reduce_schedule(order, sum(line['total_cents'] for line in result))


def pickup_response(order, answer, missing, actor, source):
    if not operational(order):
        abort(409, description='Only approved, active orders can be collected.')
    if answer not in ('yes', 'no', 'missing'):
        abort(400, description='Choose all received, some items missing, or not collected.')
    stamp = now().isoformat()
    if answer == 'missing':
        if not order.get('workflow_version'):
            abort(409, description='Ask an admin to review this legacy order before reporting item shortages.')
        if not isinstance(missing, list) or not missing:
            abort(400, description='Specify the missing products and quantities.')
        approved = {line['line_id']: line for line in order['approved_lines']}
        used = {}
        for claim in order['discrepancies']:
            if claim['status'] != 'rejected':
                for item in claim['items']:
                    used[item['line_id']] = used.get(item['line_id'], 0) + item['quantity']
        items = []
        seen = set()
        for entry in missing:
            if not isinstance(entry, dict) or not isinstance(entry.get('line_id'), str):
                abort(400, description='Choose valid missing items.')
            key = entry['line_id']
            quantity = entry.get('quantity')
            if key in seen or key not in approved or type(quantity) is not int or quantity < 1:
                abort(400, description='Enter positive whole quantities for distinct approved items.')
            if quantity + used.get(key, 0) > approved[key]['quantity']:
                abort(400, description='Missing quantities exceed the approved quantity available to report.')
            seen.add(key)
            items.append(dict(approved[key], quantity=quantity,
                              total_cents=quantity * approved[key]['unit_price_cents']))
        order['discrepancies'].append(dict(id=str(uuid.uuid4()), items=items, status='pending',
                                           reported_at=stamp, reported_by=actor, source=source))
    if answer in ('yes', 'missing'):
        order.setdefault('pickup_reported_at', stamp)
    if answer == 'no' and order.get('pickup_confirmed_at'):
        order['collection_disputed_at'] = stamp
        order.pop('collection_dispute_resolved_at', None)
    elif answer == 'yes' and order.get('collection_disputed_at'):
        order['collection_dispute_resolved_at'] = stamp
        order['collection_dispute_resolved_by'] = actor
    order.update(pickup_response_answer=answer, pickup_response_at=stamp,
                 pickup_response_source=source)
    if any(c['status'] in ('pending', 'replacement_pending') for c in order.get('discrepancies', [])):
        order['order_status'] = 'Pickup discrepancy - admin review / replacement pending'
    elif answer == 'no':
        order['order_status'] = ('Collection disputed - employee reports not collected'
                                 if order.get('pickup_confirmed_at') else 'Awaiting pickup - employee reports not collected')
    else:
        order['order_status'] = ('Completed - collection confirmed' if order.get('pickup_confirmed_at')
                                 else 'Employee reported pickup - awaiting verification')
    if order.get('workflow_version'):
        order['order_version'] += 1


def save_order(db, order, actor, action, detail, sync_status=None):
    parameters = [order['total_cents'], json.dumps(order)]
    sql = 'UPDATE orders SET total=?,payload=?'
    if sync_status is not None:
        sql += ',sync_status=?'
        parameters.append(sync_status)
    db.execute(sql + ' WHERE id=?', (*parameters, order['id']))
    db.execute('INSERT INTO audit VALUES(?,?,?,?)',
               (now().isoformat(), actor, action, json.dumps(dict(order_id=order['id'], **detail))))


def approve_saved_order(db, order, sync, actor, reason, entries):
    if order.get('approval_state') != 'pending':
        abort(409, description='Only orders awaiting approval can be edited.')
    before = deepcopy(order['lines'])
    apply_quantities(order, entries)
    if (sync not in ('pending', 'demo') or order.get('payment_received_at')
            or order.get('pickup_reported_at')
            or any(not p.get('voided_at') for p in order.get('payroll_payments', []))):
        abort(409, description='This order has processing history and requires reconciliation before approval.')
    order['order_version'] += 1
    order.update(approved_at=now().isoformat(), approved_by=actor, approval_reason=reason,
                 approval_state='approved' if order['lines'] else 'cancelled',
                 approved_lines=deepcopy(order['lines']))
    order['order_status'] = 'Approved - awaiting pickup' if order['lines'] else 'Cancelled - no items available'
    from .order_documents import issue_document
    if order['lines']:
        issue_document(db, order, 'invoice', actor, reason)
    else:
        issue_document(db, order, 'proforma', actor, 'Cancelled: ' + reason)
    save_order(db, order, actor, 'order_approved' if order['lines'] else 'order_cancelled',
               {'before': before, 'after': order['lines'], 'reason': reason},
               sync_status=sync if order['lines'] else 'cancelled')


def delete_saved_order(db, order, sync, actor, reason):
    if any(c['status'] in ('pending', 'replacement_pending', 'credit_reconciliation')
           for c in order.get('discrepancies', [])):
        abort(409, description='Resolve outstanding pickup discrepancies before deleting this order.')
    processed = bool(
        order.get('approval_state') == 'approved' or order.get('reconciliation_required')
        or order.get('pickup_reported_at') or order.get('pickup_confirmed_at')
        or order.get('payment_received_at')
        or any(not p.get('voided_at') for p in order.get('payroll_payments', []))
        or sync in ('sending', 'synced', 'uncertain', 'adjustment_review', 'adjustment_reconciled')
        or order.get('payroll_status', 'Not submitted') not in ('Not submitted', 'Not applicable - COD'))
    order.update(deleted_at=now().isoformat(), deleted_by=actor, deletion_reason=reason,
                 order_status_before_deletion=order['order_status'], order_status='Deleted',
                 deletion_requires_reconciliation=processed, sync_status_before_deletion=sync)
    if order.get('workflow_version'):
        order['order_version'] += 1
    save_order(db, order, actor, 'delete_order', {'reason': reason, 'requires_reconciliation': processed},
               sync_status='deletion_review' if processed else 'deleted')


def register(app, admin, accessible_order):
    def load(db, order_id, include_deleted=False):
        row = db.execute('SELECT payload,sync_status FROM orders WHERE id=?', (order_id,)).fetchone()
        if not row:
            abort(404)
        order = json.loads(row[0])
        if order.get('deleted_at') and not include_deleted:
            abort(409, description='Deleted orders cannot be amended.')
        return order, row[1]

    @app.get('/admin/orders/<order_id>/review')
    def review_order(order_id):
        admin()
        with connect(app.config['DB']) as db:
            order, sync = load(db, order_id, include_deleted=True)
        return render_template('order_review.html', order=order, sync_status=sync)

    @app.post('/admin/orders/<order_id>/document-deliveries/<document_id>/review')
    def review_uncertain_delivery(order_id, document_id):
        user = admin()
        data = request.get_json()
        if not isinstance(data, dict):
            abort(400, description='Enter valid delivery review details.')
        reason = reason_from(data)
        if type(data.get('sent')) is not bool:
            abort(400, description='Confirm whether the provider accepted this specific document email.')
        with connect(app.config['DB']) as db:
            db.begin_write()
            order, _ = load(db, order_id, include_deleted=True)
            require_version(order, data)
            from .order_documents import review_document_delivery
            try:
                review_document_delivery(db, order, document_id, user['sub'], reason, data['sent'])
            except ValueError as error:
                abort(409, description=str(error))
            db.execute('UPDATE orders SET payload=? WHERE id=?', (json.dumps(order), order_id))
        return jsonify(order)

    @app.post('/admin/orders/<order_id>/reconcile-cancellation')
    def reconcile_cancelled_order(order_id):
        user = admin()
        data = request.get_json()
        if not isinstance(data, dict):
            abort(400, description='Enter valid reconciliation details.')
        reason = reason_from(data)
        if data.get('confirm_reconciled') is not True:
            abort(400, description='Confirm that invoice, payment, collection and export reconciliation is complete.')
        with connect(app.config['DB']) as db:
            db.begin_write()
            order, sync = load(db, order_id, include_deleted=True)
            require_version(order, data)
            if not order.get('deleted_at') or not order.get('deletion_requires_reconciliation'):
                abort(409, description='Only deleted orders awaiting reconciliation can be closed here.')
            order.update(deletion_requires_reconciliation=False, reconciliation_required=False,
                         cancellation_reconciled_at=now().isoformat(),
                         cancellation_reconciled_by=user['sub'], cancellation_reconciliation_reference=reason)
            if order.get('workflow_version'):
                order['order_version'] += 1
            save_order(db, order, user['sub'], 'cancelled_order_reconciled', {'reason': reason},
                       sync_status='deleted')
        return jsonify(order)

    @app.post('/admin/orders/<order_id>/review')
    def approve_order(order_id):
        user = admin()
        data = request.get_json()
        if not isinstance(data, dict):
            abort(400, description='Enter valid order review details.')
        action = data.get('action')
        if action not in ('preview', 'approve', 'review_legacy'):
            abort(400, description='Choose preview, approve, or review legacy order.')
        with connect(app.config['DB']) as db:
            db.begin_write()
            order, sync = load(db, order_id)
            require_version(order, data)
            if action == 'review_legacy':
                if order.get('workflow_version'):
                    abort(409, description='This order already uses the approval workflow.')
                if (sync not in ('pending', 'demo') or order.get('payment_received_at')
                        or order.get('pickup_reported_at') or order.get('pickup_confirmed_at')
                        or order.get('payroll_status', 'Not submitted') not in ('Not submitted', 'Not applicable - COD')
                        or any(not p.get('voided_at') for p in order.get('payroll_payments', []))):
                    abort(409, description='This legacy order has processing history. Reconcile it before amendment.')
                reason = reason_from(data)
                order['legacy_original'] = deepcopy(order)
                initialize_order(order)
                order['order_status'] = 'Submitted - awaiting approval'
                from .order_documents import issue_document
                issue_document(db, order, 'proforma', user['sub'], 'Explicit legacy warehouse review: ' + reason)
                save_order(db, order, user['sub'], 'legacy_order_review_started', {'reason': reason})
                return jsonify(order)
            if order.get('approval_state') != 'pending':
                abort(409, description='Only orders awaiting approval can be edited.')
            if action == 'preview':
                apply_quantities(order, data.get('lines'))
                return jsonify(order)
            approve_saved_order(db, order, sync, user['sub'], reason_from(data), data.get('lines'))
        return jsonify(order)

    @app.get('/orders/<order_id>/pickup')
    def pickup_items(order_id):
        _, order = accessible_order(order_id)
        if not operational(order):
            abort(409, description='This order is not approved for pickup.')
        return render_template('order_pickup.html', order=order)

    @app.post('/admin/orders/<order_id>/discrepancies/<claim_id>')
    def resolve_discrepancy(order_id, claim_id):
        user = admin()
        data = request.get_json()
        if not isinstance(data, dict):
            abort(400, description='Enter valid discrepancy details.')
        reason = reason_from(data)
        action = data.get('action')
        with connect(app.config['DB']) as db:
            db.begin_write()
            order, sync = load(db, order_id)
            require_version(order, data)
            claim = next((c for c in order.get('discrepancies', []) if c['id'] == claim_id), None)
            allowed = {'pending': ('reject', 'replace', 'credit'),
                       'replacement_pending': ('fulfilled',),
                       'credit_reconciliation': ('reconciled',)}
            if not claim or action not in allowed.get(claim['status'], ()):
                abort(409, description='This discrepancy changed or the selected action is not available.')
            from .order_documents import issue_document
            credit_items = None
            if action == 'credit':
                if sync == 'sending':
                    abort(409, description='An export is in progress. Wait for its result before adjusting this order.')
                before_total = order['total_cents']
                missing = {item['line_id']: item['quantity'] for item in claim['items']}
                entries = [dict(line_id=line['line_id'],
                                quantity=line['quantity'] - missing.get(line['line_id'], 0))
                           for line in order['lines']]
                if set(missing) - {line['line_id'] for line in order['lines']}:
                    abort(409, description='These items were already financially adjusted.')
                apply_quantities(order, entries)
                paid = (order.get('cod_received_cents', before_total) if order.get('payment_received_at')
                        else sum(p['amount_cents'] for p in order.get('payroll_payments', []) if not p.get('voided_at')))
                refunded = sum(p['amount_cents'] for p in order.get('financial_refunds', []))
                claim.update(adjustment_cents=before_total - order['total_cents'],
                             refund_due_cents=max(0, paid - refunded - order['total_cents']))
                order.setdefault('financial_adjustments', []).append(dict(
                    claim_id=claim_id, amount_cents=claim['adjustment_cents'], at=now().isoformat()))
                needs_reconciliation = bool(paid or sync not in ('pending', 'demo')
                                            or order.get('payroll_status') not in ('Not submitted', 'Not applicable - COD'))
                claim['status'] = 'credit_reconciliation' if needs_reconciliation else 'credited'
                order['reconciliation_required'] = needs_reconciliation or order.get('reconciliation_required', False)
                order['payment_status'] = ('Financial adjustment - reconciliation required' if needs_reconciliation
                                           else 'Adjusted - awaiting payment')
                credit_items = deepcopy(claim['items'])
                if needs_reconciliation:
                    sync = 'adjustment_review'
            elif action == 'reconciled':
                paid = (order.get('cod_received_cents', order['original_total_cents'])
                        if order.get('payment_received_at') else
                        sum(p['amount_cents'] for p in order.get('payroll_payments', []) if not p.get('voided_at')))
                refunded = sum(p['amount_cents'] for p in order.get('financial_refunds', []))
                outstanding = max(0, paid - refunded - order['total_cents'])
                if type(data.get('refund_amount_cents')) is not int or data['refund_amount_cents'] != outstanding:
                    abort(409, description=f'Record the actual completed refund of JMD {outstanding/100:,.2f}, or correct the payroll ledger first. No refund is made automatically.')
                if outstanding:
                    order.setdefault('financial_refunds', []).append(dict(
                        amount_cents=outstanding, at=now().isoformat(), recorded_by=user['sub'],
                        reference=reason, claim_id=claim_id))
                claim['status'] = 'credited'
                claim['reconciliation_reference'] = reason
                order['reconciliation_required'] = any(
                    c['status'] == 'credit_reconciliation' for c in order['discrepancies'])
                # Keep exported adjustments out of the append-only export queue.
                if sync == 'adjustment_review' and not order['reconciliation_required']:
                    sync = 'adjustment_reconciled'
            else:
                claim['status'] = {'reject': 'rejected', 'replace': 'replacement_pending',
                                   'fulfilled': 'replaced'}[action]
            claim.update(reviewed_at=now().isoformat(), reviewed_by=user['sub'], reason=reason)
            order['order_version'] += 1
            pending = any(c['status'] in ('pending', 'replacement_pending', 'credit_reconciliation')
                          for c in order['discrepancies'])
            order['order_status'] = ('Pickup discrepancy - resolution pending' if pending
                                     else 'Pickup discrepancy resolved')
            if credit_items is not None:
                credit = deepcopy(order)
                credit['lines'] = credit_items
                credit['subtotal_cents'] = credit['total_cents'] = claim['adjustment_cents']
                credit['payments'] = []
                credit['payment_terms'] = dict(order['payment_terms'], schedule=[], credit_months=0)
                credit['credit_for_invoice'] = next(
                    (document['number'] for document in reversed(order['documents'])
                     if document['kind'] == 'invoice'), '')
                issue_document(db, credit, 'credit_note', user['sub'], reason)
                for key in ('documents', 'current_document_id', 'document_deliveries',
                            'invoice_email_status', 'invoice_email_error_code'):
                    if key in credit:
                        order[key] = credit[key]
            else:
                issue_document(db, order, 'update', user['sub'],
                               'Pickup discrepancy ' + claim['status'] + ': ' + reason)
            save_order(db, order, user['sub'], 'pickup_discrepancy_' + action,
                       {'claim_id': claim_id, 'reason': reason}, sync_status=sync)
        return jsonify(order)
