const MAX_AWAKE = 6;
const awakeQueue: Array<() => void> = [];

export function claim(fn: () => void) {
  const i = awakeQueue.indexOf(fn);
  if (i >= 0) awakeQueue.splice(i, 1);
  awakeQueue.push(fn);
  while (awakeQueue.length > MAX_AWAKE) awakeQueue.shift()?.();
}

export function unclaim(fn: () => void) {
  const i = awakeQueue.indexOf(fn);
  if (i >= 0) awakeQueue.splice(i, 1);
}
