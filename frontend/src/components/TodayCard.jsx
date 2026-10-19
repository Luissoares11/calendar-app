import { useEffect, useState } from 'react'
import { fetchClassesOn } from '../api/calendarClient'
import { CATEGORY_COLORS } from './SidePanel'
import { courseColor, dateKey, timeOf } from '../utils/scheduleUtils'

// Classes and events happening today, merged in time order.
// `events` is the app's event list; classes come from the schedule endpoint.
export default function TodayCard({ events, onRefresh }) {
  const [today, setToday] = useState(() => dateKey(new Date()))
  const [classes, setClasses] = useState([])
  const [status, setStatus] = useState('loading') // 'loading' | 'ready' | 'error'
  const [reloadKey, setReloadKey] = useState(0)

  // Track the day: check every minute (so the card moves to the new day at midnight),
  // and reload everything when the app comes back to the foreground
  useEffect(() => {
    const checkDay = (reload) => {
      setToday(dateKey(new Date()))
      if (reload) {
        setReloadKey(k => k + 1)
        if (onRefresh) onRefresh()
      }
    }

    const interval = setInterval(() => checkDay(false), 60 * 1000)
    const onFocus = () => checkDay(true)
    const onVisible = () => {
      if (document.visibilityState === 'visible') checkDay(true)
    }
    window.addEventListener('focus', onFocus)
    document.addEventListener('visibilitychange', onVisible)

    return () => {
      clearInterval(interval)
      window.removeEventListener('focus', onFocus)
      document.removeEventListener('visibilitychange', onVisible)
    }
  }, [onRefresh])

  useEffect(() => {
    let cancelled = false
    setStatus('loading')
    fetchClassesOn(today)
      .then(data => {
        if (!cancelled) {
          setClasses(data)
          setStatus('ready')
        }
      })
      .catch(() => {
        if (!cancelled) {
          setClasses([])
          setStatus('error')
        }
      })
    return () => {
      cancelled = true
    }
  }, [today, reloadKey])

  // Only today's items are shown, so yesterday's data never appears after midnight
  const todaysClasses = classes.filter(c => c.day === today)
  const todaysEvents = events.filter(e => e.date === today)

  const rows = [
    ...todaysClasses.map(c => ({
      key: `class-${c.id}`,
      isClass: true,
      time: timeOf(c.start),
      endTime: timeOf(c.end),
      title: c.title,
      location: c.location,
      color: courseColor(c.course_code)
    })),
    ...todaysEvents.map(e => ({
      key: `event-${e.id}`,
      isClass: false,
      time: e.start_time || '',
      endTime: '',
      title: e.title,
      location: '',
      color: CATEGORY_COLORS[e.category] || CATEGORY_COLORS.other
    }))
  ].sort((a, b) => (a.time || '00:00').localeCompare(b.time || '00:00'))

  return (
    <div className="dash-card">
      <div className="dash-card-title">Today</div>

      {status === 'loading' && rows.length === 0 && (
        <p className="dash-month-count">Loading...</p>
      )}
      {status === 'error' && (
        <p className="dash-month-count">Couldn't load classes. Events are still shown.</p>
      )}
      {status !== 'loading' && rows.length === 0 && (
        <p className="dash-month-count">Nothing today</p>
      )}

      {rows.map(row => (
        <div key={row.key} className="dash-upcoming-item" style={{ '--cat-color': row.color }}>
          <span className="today-time">
            <span>{row.time || 'All day'}</span>
            {row.endTime && <span className="today-time-end">{row.endTime}</span>}
          </span>
          <span className="dash-upcoming-title">
            {row.title}
            {row.location && <span className="dash-month-tasks"> · {row.location}</span>}
          </span>
          <span className="dash-chip">{row.isClass ? 'Class' : 'Event'}</span>
        </div>
      ))}
    </div>
  )
}
