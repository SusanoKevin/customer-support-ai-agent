// Polls can return out of order on a slow link. Number each request and apply a response only if nothing
// newer has been applied, so an old "not taken over" reply cannot undo a takeover on screen (log F20).
export interface LatestGuard {
  next: () => number;
  accept: (id: number) => boolean;
}

export function createLatestGuard(): LatestGuard {
  let issued = 0;
  let applied = 0;
  return {
    next: () => {
      issued += 1;
      return issued;
    },
    accept: (id) => {
      if (id < applied) return false;
      applied = id;
      return true;
    },
  };
}
