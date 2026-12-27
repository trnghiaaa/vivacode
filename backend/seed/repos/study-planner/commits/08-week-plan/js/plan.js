export const MAX_MINUTES_PER_DAY = 180;
const BLOCK = 60;

export function weekDays(start) {
  const days = [];
  const day = new Date(`${start}T00:00:00Z`);
  for (let i = 0; i < 7; i++) {
    days.push(day.toISOString().slice(0, 10));
    day.setUTCDate(day.getUTCDate() + 1);
  }
  return days;
}

export function planWeek(tasks, start) {
  const days = weekDays(start).map((date) => ({ date, minutes: 0, blocks: [] }));
  const unplanned = [];
  const open = tasks.filter((task) => !task.done);
  open.sort((a, b) => a.due.localeCompare(b.due));

  for (const task of open) {
    let left = task.minutes;
    while (left > 0) {
      const size = Math.min(left, BLOCK);
      const day = lightestDay(days, task.due, size);
      if (day === null) {
        unplanned.push({ title: task.title, minutes: left });
        break;
      }
      day.blocks.push({ title: task.title, minutes: size });
      day.minutes += size;
      left -= size;
    }
  }
  return { days, unplanned };
}

function lightestDay(days, due, size) {
  let best = null;
  for (const day of days) {
    if (day.date >= due || day.minutes + size > MAX_MINUTES_PER_DAY) {
      continue;
    }
    if (best === null || day.minutes < best.minutes) {
      best = day;
    }
  }
  return best;
}
