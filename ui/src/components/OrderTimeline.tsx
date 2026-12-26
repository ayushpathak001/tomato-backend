import { Check, Circle, CircleAlert } from 'lucide-react'
import type { OrderResponse, OrderStatus, UserRole } from '../api/client'

const orderedStatuses: OrderStatus[] = [
  'created',
  'placed',
  'accepted',
  'preparing',
  'ready_for_dispatch',
  'dispatching',
  'assigned',
  'picked_up',
  'delivered',
]

const transitions: Record<OrderStatus, OrderStatus[]> = {
  pending_payment: ['created', 'cancelled'],
  created: ['placed', 'preparing', 'ready_for_dispatch', 'cancelled'],
  placed: ['accepted', 'cancelled'],
  accepted: ['preparing', 'cancelled'],
  preparing: ['ready_for_dispatch', 'cancelled'],
  ready: ['ready_for_dispatch', 'cancelled'],
  ready_for_dispatch: ['dispatching', 'assigned', 'cancelled'],
  dispatching: ['assigned', 'ready_for_dispatch', 'cancelled'],
  assigned: ['picked_up', 'cancelled'],
  picked_up: ['delivered'],
  delivered: [],
  cancelled: [],
}

const roleTargets: Record<UserRole, OrderStatus[]> = {
  admin: [
    'pending_payment',
    'created',
    'placed',
    'accepted',
    'preparing',
    'ready',
    'ready_for_dispatch',
    'dispatching',
    'assigned',
    'picked_up',
    'delivered',
    'cancelled',
  ],
  restaurant: ['accepted', 'preparing', 'ready', 'ready_for_dispatch', 'cancelled'],
  rider: ['picked_up', 'delivered'],
  customer: ['cancelled'],
}

function label(status: string): string {
  return status.replaceAll('_', ' ')
}

export function OrderTimeline({
  order,
  role,
  onTransition,
  conflict = false,
}: {
  order: OrderResponse
  role: UserRole | null
  onTransition?: (status: OrderStatus) => void
  conflict?: boolean
}) {
  const current = order.status
  const stepIndex = orderedStatuses.indexOf(current)
  const next = transitions[current].filter((status) => role && roleTargets[role].includes(status))

  return (
    <section className="timeline-card">
      <div className="section-heading">
        <div>
          <span className="eyebrow">Order lifecycle</span>
          <h3>Order #{order.id}</h3>
        </div>
        {conflict && (
          <span className="conflict-badge">
            <CircleAlert size={13} /> 409 conflict
          </span>
        )}
      </div>
      <div className="timeline-track">
        {orderedStatuses.map((status, index) => {
          const complete = stepIndex >= 0 && index < stepIndex
          const active = status === current
          return (
            <div className={`timeline-step ${complete ? 'complete' : ''} ${active ? 'active' : ''}`} key={status}>
              <span className="timeline-dot">
                {complete ? <Check size={12} /> : <Circle size={8} />}
              </span>
              <span>{label(status)}</span>
            </div>
          )
        })}
      </div>
      {current === 'cancelled' && <p className="timeline-terminal">This order was cancelled.</p>}
      {current === 'delivered' && <p className="timeline-terminal">Delivery complete.</p>}
      {onTransition && (
        <div className="transition-actions">
          {next.length ? (
            next.map((target) => (
              <button className="button button-secondary button-small" key={target} onClick={() => onTransition(target)}>
                Move to {label(target)}
              </button>
            ))
          ) : (
            <span className="muted-copy">No valid next transition for this role.</span>
          )}
        </div>
      )}
      <div className="timeline-footnote">
        Current state: <strong>{label(current)}</strong>
      </div>
    </section>
  )
}
