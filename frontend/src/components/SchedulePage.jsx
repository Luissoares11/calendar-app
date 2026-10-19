import { useEffect, useMemo, useRef, useState } from 'react'
import { flushSync } from 'react-dom'
import { fetchSchedule, importSchedule } from '../api/calendarClient'
import {
  buildWeeks,
  courseColor,
  dateKey,
  formatWeekRange,
  initialWeekIndex,
  layoutDay,
  pad,
  timeAxis
} from '../utils/scheduleUtils'

const HOUR_PX = 52
const AXIS_WIDTH = 40
const WEEKDAY_LETTERS = ['M', 'T', 'W', 'T', 'F', 'S', 'S']
const SWIPE_MIN_PX = 60          // a swipe this long changes the week
const SLIDE_MS = 250
const CENTER = 'translateX(-33.3333%)' // the track holds three weeks; this shows the middle one

const prefersReducedMotion = () =>
  typeof window !== 'undefined' && window.matchMedia?.('(prefers-reduced-motion: reduce)').matches

export default function SchedulePage() {
  const [classes, setClasses] = useState([])
  const [loading, setLoading] = useState(true)
  const [importing, setImporting] = useState(false)
  const [error, setError] = useState('')
  const [weekIndex, setWeekIndex] = useState(0)
  const fileInput = useRef(null)
  const viewport = useRef(null)
  const track = useRef(null)
  const gesture = useRef(null)     // state of the current touch: start point, direction, distance
  const sliding = useRef(false)    // true while a slide animation runs
  const slideTimer = useRef(null)

  const weeks = useMemo(() => buildWeeks(classes), [classes])
  const axis = useMemo(() => timeAxis(classes), [classes])
  const classesByDay = useMemo(() => {
    const grouped = {}
    classes.forEach(c => {
      (grouped[c.day] ||= []).push(c)
    })
    return grouped
  }, [classes])

  // Load once when the page opens, then show the initial week
  useEffect(() => {
    fetchSchedule()
      .then(data => {
        setClasses(data)
        setWeekIndex(initialWeekIndex(buildWeeks(data)))
      })
      .catch(err => setError(err.message))
      .finally(() => setLoading(false))

    return () => clearTimeout(slideTimer.current)
  }, [])

  // Move the track directly (no React re-render per touch move)
  function setTrack(transform, animate) {
    const el = track.current
    if (!el) return
    el.style.transition = animate && !prefersReducedMotion() ? `transform ${SLIDE_MS}ms ease-out` : 'none'
    el.style.transform = transform
  }

  // Slide to another week: the track moves to the neighbour, then the new week is put in the middle
  function slideTo(target) {
    if (sliding.current || target === weekIndex || target < 0 || target >= weeks.length) return
    const forward = target > weekIndex
    sliding.current = true
    setTrack(forward ? 'translateX(-66.6666%)' : 'translateX(0%)', true)

    const finish = () => {
      flushSync(() => setWeekIndex(target))
      setTrack(CENTER, false)
      sliding.current = false
    }
    slideTimer.current = setTimeout(finish, prefersReducedMotion() ? 0 : SLIDE_MS)
  }

  function handleTouchStart(e) {
    if (sliding.current || weeks.length < 2) return
    const touch = e.touches[0]
    gesture.current = { x: touch.clientX, y: touch.clientY, mode: null, dx: 0 }
  }

  function handleTouchMove(e) {
    const g = gesture.current
    if (!g) return
    const touch = e.touches[0]
    const dx = touch.clientX - g.x
    const dy = touch.clientY - g.y

    // Decide once whether this gesture is a horizontal swipe or a vertical scroll
    if (!g.mode && (Math.abs(dx) > 8 || Math.abs(dy) > 8)) {
      g.mode = Math.abs(dx) > Math.abs(dy) ? 'h' : 'v'
      // If the grid itself scrolls sideways, leave the gesture to it
      const scrollsSideways = [...viewport.current.querySelectorAll('.sched-scroll')]
        .some(el => el.scrollWidth > el.clientWidth + 1)
      if (scrollsSideways) g.mode = 'v'
    }
    if (g.mode !== 'h') return

    g.dx = dx
    const forward = dx < 0
    const target = weekIndex + (forward ? 1 : -1)
    const hasTarget = target >= 0 && target < weeks.length
    // Stiff resistance at the first and last week
    const shown = hasTarget ? dx : dx * 0.3
    setTrack(`translateX(calc(-33.3333% + ${shown}px))`, false)
  }

  function handleTouchEnd() {
    const g = gesture.current
    gesture.current = null
    if (!g || g.mode !== 'h') return

    const forward = g.dx < 0
    const target = weekIndex + (forward ? 1 : -1)
    const far = Math.abs(g.dx) >= Math.min(SWIPE_MIN_PX, viewport.current.clientWidth * 0.25)
    if (far && target >= 0 && target < weeks.length) {
      slideTo(target)
    } else {
      setTrack(CENTER, true) // snap back
    }
  }

  async function handleFileChange(e) {
    const file = e.target.files[0]
    e.target.value = '' // allow picking the same file again
    if (!file) return

    setImporting(true)
    setError('')
    try {
      await importSchedule(file)
      const data = await fetchSchedule()
      setClasses(data)
      setWeekIndex(initialWeekIndex(buildWeeks(data)))
    } catch (err) {
      setError(err.message)
    } finally {
      setImporting(false)
    }
  }

  const importButton = (
    <button
      className="sched-button"
      onClick={() => fileInput.current.click()}
      disabled={importing}
    >
      {importing ? 'Importing...' : 'Import .ics'}
    </button>
  )

  const hiddenInput = (
    <input
      ref={fileInput}
      type="file"
      accept=".ics,text/calendar"
      onChange={handleFileChange}
      hidden
    />
  )

  if (loading) {
    return (
      <div className="schedule-page">
        <div className="empty-state">
          <div className="loading-spinner"></div>
          <p>Loading...</p>
        </div>
      </div>
    )
  }

  if (classes.length === 0) {
    return (
      <div className="schedule-page">
        <div className="sched-empty">
          <p>No schedule imported yet.</p>
          {importButton}
          {hiddenInput}
          {error && <p className="sched-error">{error}</p>}
        </div>
      </div>
    )
  }

  const week = weeks[weekIndex]
  const totalHeight = (axis.endHour - axis.startHour) * HOUR_PX
  const today = dateKey(new Date())
  const hours = Array.from({ length: axis.endHour - axis.startHour }, (_, i) => axis.startHour + i)

  // The grid for one week: day headers, time axis, and the classes on each day
  function renderWeek(index) {
    const w = weeks[index]
    if (!w) return null
    const weekHasClasses = w.days.some(day => classesByDay[dateKey(day)])

    return (
      <div className="sched-scroll">
        <div
          className="sched-grid"
          style={{ gridTemplateColumns: `${AXIS_WIDTH}px repeat(${w.days.length}, minmax(56px, 1fr))` }}
        >
          <div />
          {w.days.map(day => {
            const isToday = dateKey(day) === today
            return (
              <div key={dateKey(day)} className={`sched-day-head ${isToday ? 'is-today' : ''}`}>
                <span>{WEEKDAY_LETTERS[(day.getDay() + 6) % 7]}</span>
                <strong>{day.getDate()}</strong>
              </div>
            )
          })}

          <div className="sched-axis" style={{ height: totalHeight }}>
            {hours.map(h => (
              <span key={h} style={{ top: (h - axis.startHour) * HOUR_PX }}>{pad(h)}:00</span>
            ))}
          </div>

          {w.days.map(day => {
            const key = dateKey(day)
            const items = layoutDay(classesByDay[key] || [])
            const isToday = key === today
            return (
              <div key={key} className={`sched-column ${isToday ? 'is-today' : ''}`} style={{ height: totalHeight }}>
                {items.map(item => {
                  const color = courseColor(item.course_code)
                  const top = (item.startMin - axis.startHour * 60) * HOUR_PX / 60
                  const height = (item.endMin - item.startMin) * HOUR_PX / 60 - 2
                  return (
                    <div
                      key={item.id}
                      className="sched-block"
                      style={{
                        top,
                        height,
                        left: `${(item.lane / item.lanes) * 100}%`,
                        width: `calc(${100 / item.lanes}% - 2px)`,
                        borderLeftColor: color,
                        background: `${color}33`
                      }}
                    >
                      <div className="sched-block-title">{item.title}</div>
                      {item.location && <div className="sched-block-meta">{item.location}</div>}
                      {item.teacher && <div className="sched-block-meta">{item.teacher}</div>}
                    </div>
                  )
                })}
              </div>
            )
          })}
        </div>

        {!weekHasClasses && <p className="sched-empty-week">No classes this week</p>}
      </div>
    )
  }

  return (
    <div className="schedule-page">
      <div className="sched-toolbar">
        {importButton}
        {hiddenInput}
      </div>
      {error && <p className="sched-error">{error}</p>}

      <div className="sched-nav">
        <button onClick={() => slideTo(weekIndex - 1)} disabled={weekIndex === 0} aria-label="Previous week">◀</button>
        <div className="sched-range">{formatWeekRange(week)}</div>
        <button onClick={() => slideTo(weekIndex + 1)} disabled={weekIndex === weeks.length - 1} aria-label="Next week">▶</button>
        <button className="sched-today" onClick={() => slideTo(initialWeekIndex(weeks))}>Today</button>
      </div>

      <div
        ref={viewport}
        className="sched-viewport"
        onTouchStart={handleTouchStart}
        onTouchMove={handleTouchMove}
        onTouchEnd={handleTouchEnd}
        onTouchCancel={handleTouchEnd}
      >
        {/* Previous, current and next week side by side; the track shows the middle one */}
        <div ref={track} className="sched-track" style={{ transform: CENTER }}>
          <div className="sched-slot">{renderWeek(weekIndex - 1)}</div>
          <div className="sched-slot">{renderWeek(weekIndex)}</div>
          <div className="sched-slot">{renderWeek(weekIndex + 1)}</div>
        </div>
      </div>
    </div>
  )
}
