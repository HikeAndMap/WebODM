import { _ } from './gettext';

const CANCEL = 1,
      REMOVE = 2,
      RESTART = 3,
      RESIZE = 4,
      IMPORT = 5,
      COMPACT = 6,
      // HikeAndMap [PATCH20]
      PAUSE = 7,
      FREEZE = 8,
      RESUME = 9;

let pendingActions = {
    [CANCEL]: {
        descr: _("Canceling...")
    },
    [REMOVE]: {
        descr: _("Deleting...")
    },
    [RESTART]: {
        descr: _("Restarting...")
    },
    [RESIZE]: {
      descr: _("Resizing images...")
    },
    [IMPORT]: {
      descr: _("Importing...")
    },
    [COMPACT]: {
      descr: _("Compacting...")
    },
    [PAUSE]: {
      descr: _("Asking the node to pause after this step...")
    },
    [FREEZE]: {
      descr: _("Freezing...")
    },
    [RESUME]: {
      descr: _("Continuing...")
    }
};

export default {
    CANCEL: CANCEL,
    REMOVE: REMOVE,
    RESTART: RESTART,
    RESIZE: RESIZE,
    IMPORT: IMPORT,
    COMPACT: COMPACT,
    PAUSE: PAUSE,
    FREEZE: FREEZE,
    RESUME: RESUME,

    description: function(pendingAction) {
      if (pendingActions[pendingAction]) return pendingActions[pendingAction].descr;
      else return "";
    }
};

