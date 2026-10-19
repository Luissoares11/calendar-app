// Pure helpers for the Schedule page. Dates are "YYYY-MM-DD" keys in local time;
// class times come from the API as Lisbon wall-clock ISO strings (e.g. 2026-09-14T09:00:00+01:00).

const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec']

const COURSE_PALETTE = ['#0a84ff', '#30d158', '#ff9f0a', '#bf5af2', '#64d2ff', '#ff375f', '#ffd60a', '#ac8e68']

export const pad = (n) => String(n).padStart(2, '0')

export function parseDateKey(key) {
  const [y, m, d] = key.split('-').map(Number)
  return new Date(y, m - 1, d)
}

export function dateKey(date) {
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}`
}

export function addDays(date, n) {
  return new Date(date.getFullYear(), date.getMonth(), date.getDate() + n)
}

// Monday of the week containing `date` (weeks start on Monday)
export function mondayOf(date) {
  const offset = (date.getDay() + 6) % 7
  return addDays(date, -offset)
}

// Start and end time of a class, as "HH:MM" wall-clock times in Lisbon
export const timeOf = (iso) => iso.slice(11, 16)
export const minutesOf = (hhmm) => Number(hhmm.slice(0, 2)) * 60 + Number(hhmm.slice(3, 5))

// Which weekdays (0 = Monday ... 6 = Sunday) have at least one class in the schedule
export function activeWeekdays(classes) {
  const active = new Set([0, 1, 2, 3, 4])
  classes.forEach(c => {
    const weekday = (parseDateKey(c.day).getDay() + 6) % 7
    active.add(weekday)
  })
  return [...active].sort((a, b) => a - b)
}

// One entry per week from the first class's week to the last class's week, including empty weeks.
// Each week lists its visible days (Mon-Fri always, Sat/Sun only if the schedule uses them).
export function buildWeeks(classes) {
  if (classes.length === 0) return []

  const days = classes.map(c => c.day).sort()
  const first = mondayOf(parseDateKey(days[0]))
  const last = mondayOf(parseDateKey(days[days.length - 1]))
  const weekdays = activeWeekdays(classes)

  const weeks = []
  for (let monday = first; monday <= last; monday = addDays(monday, 7)) {
    weeks.push({
      start: monday,
      days: weekdays.map(w => addDays(monday, w))
    })
  }
  return weeks
}

// Week to show first: the current week if today is inside the range, otherwise the nearest end
export function initialWeekIndex(weeks, today = new Date()) {
  if (weeks.length === 0) return 0
  const todayMonday = mondayOf(today).getTime()
  if (todayMonday < weeks[0].start.getTime()) return 0
  if (todayMonday > weeks[weeks.length - 1].start.getTime()) return weeks.length - 1
  return weeks.findIndex(w => w.start.getTime() === todayMonday)
}

export function formatShortDate(date) {
  return `${date.getDate()} ${MONTHS[date.getMonth()]}`
}

// "14 Sep - 18 Sep 2026", from the first to the last visible day of the week
export function formatWeekRange(week) {
  const first = week.days[0]
  const last = week.days[week.days.length - 1]
  return `${formatShortDate(first)} - ${formatShortDate(last)} ${last.getFullYear()}`
}

// Stable colour per course code, so a course always has the same colour
export function courseColor(courseCode) {
  let hash = 0
  for (const ch of courseCode) hash = (hash * 31 + ch.charCodeAt(0)) >>> 0
  return COURSE_PALETTE[hash % COURSE_PALETTE.length]
}

// Whole-hour bounds of the time axis across every class
export function timeAxis(classes) {
  if (classes.length === 0) return { startHour: 8, endHour: 18 }
  const startMin = Math.min(...classes.map(c => minutesOf(timeOf(c.start))))
  const endMin = Math.max(...classes.map(c => minutesOf(timeOf(c.end))))
  return { startHour: Math.floor(startMin / 60), endHour: Math.ceil(endMin / 60) }
}

// Place overlapping classes side by side. Returns the same items with `lane` and `lanes` set.
export function layoutDay(items) {
  const sorted = items
    .map(item => ({ ...item, startMin: minutesOf(timeOf(item.start)), endMin: minutesOf(timeOf(item.end)) }))
    .sort((a, b) => a.startMin - b.startMin || b.endMin - a.endMin)

  const result = []
  let cluster = []
  let clusterEnd = -1

  const flush = () => {
    const laneEnds = []
    cluster.forEach(item => {
      let lane = laneEnds.findIndex(end => end <= item.startMin)
      if (lane === -1) {
        lane = laneEnds.length
        laneEnds.push(item.endMin)
      } else {
        laneEnds[lane] = item.endMin
      }
      item.lane = lane
    })
    cluster.forEach(item => result.push({ ...item, lanes: laneEnds.length }))
    cluster = []
    clusterEnd = -1
  }

  sorted.forEach(item => {
    if (cluster.length && item.startMin >= clusterEnd) flush()
    cluster.push(item)
    clusterEnd = Math.max(clusterEnd, item.endMin)
  })
  flush()

  return result
}
