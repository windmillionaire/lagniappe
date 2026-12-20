// This file is auto-generated. Do not edit manually.
const STYLES = {
  "badge": {
    "builder": "ring-kind-light inline-flex items-center gap-1.5 rounded-md bg-surface py-1 pr-2.5 pl-2 text-sm/6 font-medium whitespace-nowrap text-base-default ring ring-inset sm:text-xs/5",
    "default": "lp-badge ring-kind-light inline-flex min-w-0 max-w-full items-center gap-1 overflow-hidden rounded-md bg-surface py-1 pl-2 pr-2.5 text-sm/6 font-medium whitespace-nowrap text-kind-default ring ring-inset",
    "compact": "lp-badge ring-kind-light inline-flex min-w-0 max-w-full items-center gap-1 overflow-hidden rounded-md bg-kind-bg px-2 py-0.5 text-xs/5 font-semibold whitespace-nowrap text-kind-default ring ring-inset",
    "neutral": "lp-badge inline-flex min-w-0 max-w-full items-center gap-1 overflow-hidden rounded-md bg-base-bg px-2 py-0.5 text-xs/5 font-medium whitespace-nowrap text-base-medium ring-1 ring-inset ring-base-light/60",
    "count": "lp-badge inline-flex min-w-5 items-center justify-center rounded-md bg-kind-solid px-1.5 py-0.5 text-xs/4 font-bold tabular-nums text-white",
    "icon": "icon-base text-kind-default"
  },
  "builder": {
    "component": "text-base flex cursor-move flex-row items-center gap-2.5 rounded-md bg-form-bg px-3 py-1 font-semibold text-base-dark shadow-sm outline outline-form-default hover:bg-form-light/50 hover:outline-2 hover:outline-form-dark",
    "model": "form-element rounded-md bg-base-bg p-2 text-sm data-[selected=true]:outline-2 data-[selected=true]:outline-kind-default",
    "settings": {
      "item": "group flex flex-row items-center justify-between gap-2",
      "open": "min-w-0 flex-1 cursor-pointer rounded-md border border-form-light bg-surface px-2 py-1 text-left shadow-2xs sm:text-sm transition-colors duration-100 hover:bg-surface-raised hover:outline-2 hover:outline-form-default focus-visible:bg-surface-raised focus-visible:outline-2 focus-visible:outline-form-default focus-visible:outline-offset-0",
      "section": "flex flex-col gap-1.5 sm:text-sm p-2.5 rounded-md outline bg-form-bg outline-form-default",
      "title": "sm:text-sm font-semibold flex justify-between items-center text-base-dark",
      "toggle": {
        "container": "action-icon-button size-5 transition-colors duration-100 disabled:pointer-events-none disabled:opacity-50",
        "icon": "icon-xs text-kind-default"
      }
    }
  },
  "button": {
    "submit": "grid w-full grow place-items-center rounded-md bg-kind-solid px-3 py-1.5 text-base font-semibold text-white shadow-sm action-button",
    "secondary": "grid w-full grow place-items-center rounded-md bg-surface px-3 py-1.5 text-base font-semibold text-kind-default shadow-xs action-button-secondary",
    "actionRow": "flex flex-row gap-2 sm:gap-3",
    "compactCancel": "inline-flex min-h-11 w-11 shrink-0 items-center justify-center rounded-md bg-surface px-0 py-1.5 text-base font-semibold text-kind-default shadow-xs sm:min-h-0 sm:w-10 action-button-secondary",
    "close": "ml-2 shrink-0 min-h-9 text-center text-sm sm:text-base rounded-md px-3 py-1 font-semibold border border-base-light bg-surface text-base-dark shadow-xs transition-colors hover:bg-base-bg hover:border-base-medium focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-base-medium",
    "group": "flex flex-col sm:flex-row gap-3"
  },
  "card": {
    "primary": "max-w-full w-full min-w-0 grow-0 border-base-light/50 bg-surface sm:rounded-lg sm:border sm:shadow-sm"
  },
  "checkbox": {
    "container": "grid size-5 shrink-0 place-items-center",
    "default": "form-input [grid-area:1/1] size-5 appearance-none rounded-sm text-white",
    "icon": "checkbox-icon [grid-area:1/1] pointer-events-none text-white",
    "label": "flex flex-row items-start gap-2 font-semibold text-base-dark sm:text-sm py-1"
  },
  "datePicker": {
    "wrap": "lp-date-wrap relative inline-flex w-full items-center",
    "trigger": "lp-date-trigger",
    "popover": "lp-dp-popover"
  },
  "disclosure": {
    "summary": "flex min-h-9 w-full cursor-pointer list-none items-center justify-between gap-3 sm:min-h-0 [&::-webkit-details-marker]:hidden",
    "chevron": "shrink-0 text-base-medium transition-transform duration-150 motion-reduce:transition-none group-open:rotate-180"
  },
  "dropdown": {
    "divider": "my-1 border-0 border-t border-base-light/60",
    "menu": "lp-popover-panel lp-popover-menu min-w-37.5 flex-col gap-1 rounded-md bg-surface p-1 shadow-lg outline outline-base-light/50",
    "icon": "dropdown-option-icon",
    "option": {
      "action": "dropdown-option dropdown-option-action cursor-default",
      "flow": "dropdown-option dropdown-option-flow cursor-default",
      "clear": "dropdown-option dropdown-option-flow dropdown-option-clear cursor-pointer text-base-medium font-normal",
      "multiple": "dropdown-option-multiple"
    },
    "panel": "lp-popover-panel p-1 scrollbar-thin scrollbar-thumb-base-light scrollbar-track-transparent max-h-96 min-w-64 overflow-y-auto rounded-md bg-surface shadow-lg outline outline-base-light/50",
    "empty": "px-3 py-2 text-sm italic text-base-medium",
    "emptyWithAction": "mt-1 border-t border-base-light/50 px-3 pt-2.5 pb-1.5 text-sm italic text-base-medium",
    "search": {
      "result": "dropdown-option dropdown-option-flow cursor-default",
      "link": "dropdown-option dropdown-option-flow cursor-pointer",
      "more": "dropdown-option dropdown-option-flow font-semibold text-base-default italic"
    }
  },
  "editor": {
    "markdownSource": "markdown-source",
    "toolbar": {
      "container": {
        "page": "group/toolbar sticky top-16 z-40 border-b border-base-light/50 bg-base-bg p-4 sm:border-t sm:px-6",
        "project": "group/toolbar sticky top-16 z-40 border-b border-base-light/50 bg-base-bg p-4 sm:border-t sm:px-6",
        "form": "group/toolbar relative border-b border-base-light/50 bg-base-bg p-4 sm:p-6",
        "email": "group/toolbar relative border-b border-base-light/50 bg-base-bg p-2 sm:p-4",
        "default": "group/toolbar relative mt-4 border-base-light/50 bg-base-bg"
      },
      "divider": "mx-1 hidden h-6 w-px bg-base-light/50 md:block md:first:hidden md:last:hidden",
      "section": "flex flex-row flex-wrap items-center gap-1.5 sm:gap-2",
      "utilities": "flex items-center gap-1.5 sm:gap-2 @[49rem]/toolbar-row:ml-auto",
      "saveStatus": "pointer-events-none absolute top-[calc(100%+0.375rem)] right-3 z-10 inline-flex items-center rounded-md border border-base-light/60 bg-surface/90 px-2 py-0.5 text-xs font-medium text-base-medium shadow-2xs backdrop-blur-xs whitespace-nowrap",
      "tool": "grid size-8 place-items-center rounded-md bg-surface outline outline-base-light/50 shadow-sm",
      "menu": "flex min-h-8 w-fit flex-row items-center gap-0.5 sm:gap-1 rounded-md bg-surface outline outline-base-light/50 px-1.5 sm:px-2 py-1 text-center text-base font-semibold shadow-sm",
      "optionHeader": "text-lg font-bold pt-2 text-kind-default pb-1",
      "markdownPrompt": "mt-4 hidden flex-col gap-2 rounded-md border border-file-light bg-file-bg p-4 data-[active=true]:flex",
      "markdownPromptMessage": "text-sm text-base-default",
      "markdownPromptActions": "flex flex-col gap-2 sm:flex-row",
      "markdownPromptKeep": "grid w-full grow place-items-center rounded-md border border-base-light bg-surface px-3 py-1.5 text-base font-semibold text-base-dark shadow-sm hover:bg-base-bg focus-visible:outline-2 focus-visible:outline-kind-default",
      "markdownPromptStatus": "empty:hidden text-sm font-semibold text-delete-default",
      "tools": "flex flex-row flex-wrap items-center gap-2 sm:gap-3",
      "imageSettings": "group mt-4 hidden flex-row flex-wrap items-center gap-2 group-data-[open-form='setImage']/toolbar:flex",
      "iconContext": "editor-toolbar-icon-context",
      "portalIconContext": "editor-toolbar-portal-icon-context",
      "menuIcon": "editor-toolbar-menu-icon",
      "caret": "editor-toolbar-caret opacity-50"
    },
    "container": "html-content min-h-72 px-4 pt-6 pb-4 focus:outline-none sm:px-6 sm:pt-8 sm:pb-6"
  },
  "entity": {
    "name": {
      "wrapper": "min-w-0",
      "parent": "inline-block max-w-full overflow-hidden text-ellipsis align-bottom whitespace-nowrap",
      "separator": "mx-2 text-base-medium"
    }
  },
  "form": {
    "footer": {
      "container": "form-footer",
      "inner": "form-footer-inner"
    },
    "header": {
      "container": "flex flex-row items-center justify-between gap-6",
      "title": "text-lg font-semibold text-kind-default flex flex-row items-center gap-2",
      "controls": "header-controls flex flex-row items-center gap-1"
    },
    "icon": "form-field-action inline-flex h-6 items-center gap-1 rounded-md px-1.5 text-xs font-medium text-kind-default transition-colors hover:bg-base-bg hover:text-kind-dark focus-visible:bg-surface-raised/80 focus-visible:text-kind-dark focus-visible:outline-2 focus-visible:outline-kind-default disabled:pointer-events-none disabled:opacity-50 cursor-pointer",
    "linkLabel": "form-link-label",
    "table": {
      "body": "divide-y-kind-bg w-full border-t border-base-light",
      "container": "max-w-full flex flex-col gap-2 min-w-0",
      "table": "w-max min-w-full table-auto border-collapse bg-surface sm:text-sm",
      "form": "table-container rounded-md p-4 flex flex-col gap-6 bg-base-bg",
      "cell": {
        "th": "w-72 min-w-48 max-w-88 p-3 text-left font-medium whitespace-nowrap",
        "default": "w-72 min-w-48 max-w-88 px-3 py-2 align-top text-left font-medium whitespace-normal [overflow-wrap:anywhere]",
        "compact": {
          "th": "w-28 min-w-24 max-w-32 p-3 text-left font-medium leading-snug whitespace-normal",
          "default": "w-28 min-w-24 max-w-32 px-3 py-2 align-top text-left font-medium whitespace-nowrap"
        },
        "title": "flex flex-row items-center gap-1"
      },
      "rowActions": "table-row-actions absolute top-0 right-0 z-20 m-0 flex h-8 w-max flex-row items-center rounded-bl-md border-b border-l border-kind-bg bg-base-bg px-1",
      "rowActionCell": "sticky right-0 z-20 w-px min-w-px max-w-px p-0 align-top overflow-visible",
      "rowActionHeader": "w-px min-w-px max-w-px p-0",
      "actionButton": "inline-flex size-6 items-center justify-center rounded-md leading-none text-kind-default transition-colors duration-100 hover:bg-kind-bg hover:text-kind-dark focus-visible:bg-kind-bg focus-visible:text-kind-dark focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-kind-default disabled:pointer-events-none disabled:opacity-50 cursor-pointer"
    },
    "todo": {
      "container": "max-w-full flex min-w-0 flex-col gap-2",
      "list": "flex min-w-0 flex-col gap-1",
      "row": "flex min-h-8 min-w-0 items-center gap-2 rounded-md bg-surface/80 px-2 py-1 sm:text-sm",
      "text": "min-w-0 flex-1 text-left text-base-dark [overflow-wrap:anywhere]",
      "completeText": "text-base-dark",
      "inlineInput": "min-w-0 flex-1 border-b border-dashed border-base-medium bg-transparent px-1 py-0.5 text-base-dark focus:border-kind-default focus:outline-none",
      "actions": "ml-auto flex shrink-0 flex-row items-center gap-1"
    },
    "elementLabel": "flex flex-col gap-1 font-semibold sm:text-sm text-base-dark",
    "submission": {
      "default": "submission-outline flex min-h-10 min-w-0 w-full flex-row items-center justify-start rounded-md bg-surface/80 px-3 py-1.25 font-medium shadow-xs sm:text-sm [overflow-wrap:anywhere]",
      "grows": "submission-outline min-w-0 w-full rounded-md bg-surface/80 px-3 py-2.5 font-medium shadow-xs sm:text-sm [overflow-wrap:anywhere]",
      "chip": "inline-flex max-w-full items-center gap-1.5 rounded-md bg-kind-bg px-2.5 py-0.5 sm:text-sm font-medium text-kind-dark"
    }
  },
  "note": {
    "item": {
      "home": "group/note flex items-start justify-between gap-3 rounded-sm border border-note-light bg-note-bg px-3 py-3 text-base-dark shadow-sm",
      "page": "group/note flex w-full items-start justify-between gap-4 rounded-sm border border-note-light bg-note-bg p-4 text-base-dark shadow-sm sm:p-5"
    },
    "content": "flex min-w-0 flex-1 flex-col gap-3",
    "body": "whitespace-pre-wrap break-words text-sm font-medium leading-relaxed text-base-dark",
    "photo": {
      "home": "max-h-48 w-auto max-w-full rounded-md object-contain",
      "page": "max-h-96 w-auto max-w-full rounded-md object-contain"
    },
    "meta": "flex flex-wrap items-center gap-x-3 gap-y-1 text-xs font-normal text-base-medium",
    "discard": "grid size-7 shrink-0 place-items-center rounded-md text-base-medium hover:bg-surface-raised hover:text-delete-default focus-visible:outline-2 focus-visible:outline-delete-default",
    "empty": "rounded-sm border border-dashed border-note-light/80 bg-note-bg/40 px-4 py-3 text-sm italic text-base-medium"
  },
  "toast": {
    "region": "lp-toast-region",
    "item": "lp-toast pointer-events-auto flex w-full items-center gap-2.5 rounded-lg border border-kind-light bg-surface px-3.5 py-2.5 shadow-lg",
    "action": "shrink-0 cursor-pointer rounded-md border border-kind-light bg-kind-bg px-2.5 py-1 text-xs font-semibold text-kind-dark transition-colors hover:bg-kind-light/40 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-kind-default disabled:opacity-50",
    "dismiss": "inline-grid size-7 shrink-0 cursor-pointer place-items-center rounded-md text-base-medium transition-colors hover:bg-base-bg hover:text-base-dark focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-base-medium"
  },
  "icon": {
    "default": "text-kind-default"
  },
  "iconLabel": {
    "wrapper": "flow-root min-w-0 text-left",
    "icon": "float-left mr-2"
  },
  "index": {
    "mobile": {
      "row": "flex flex-row items-center justify-between gap-3 py-1.5 group/form",
      "status": "inline-flex items-center rounded-md border border-kind-light bg-surface/90 px-2 py-0.5 text-xs font-medium text-kind-dark",
      "unchecked": "text-base-medium invisible group-data-[active=false]/toggle:visible"
    },
    "tools": {
      "dropdown": {
        "toggle": "rounded-md px-2 py-1.5 font-semibold text-kind-default hover:bg-surface-raised hover:text-kind-dark text-right",
        "panel": "outline-kind-light absolute z-101 flex min-w-37.5 flex-col gap-1 rounded-md outline-2 bg-kind-bg p-1 shadow-lg"
      }
    }
  },
  "input": "h-10 form-input w-full rounded-md px-3 py-1.25 text-base sm:text-sm font-normal",
  "label": {
    "default": "sm:text-sm font-semibold text-base-dark",
    "column": "flex flex-col gap-1 sm:text-sm font-semibold text-base-dark",
    "row": "flex min-h-6 flex-row items-center gap-1 sm:text-sm font-semibold text-base-dark",
    "sectionHeading": "sm:text-sm font-semibold text-base-dark mb-1"
  },
  "link": {
    "default": "focus-visible:outline-none focus-visible:underline link-default",
    "emphasized": "focus-visible:outline-none focus-visible:underline link-default font-semibold",
    "title": "font-semibold focus-visible:underline link-title"
  },
  "list": {
    "itemHeader": "flex flex-row items-center justify-between gap-2 p-4 text-base font-medium sm:px-6"
  },
  "siteSettings": {
    "migration": {
      "migrationList": "mt-1 space-y-2 pl-3",
      "completion": "text-xs text-base-medium",
      "attemptList": "mt-1 space-y-1 text-xs text-base-medium"
    }
  },
  "loading": {
    "wrapper": "mt-4 space-y-3"
  },
  "manual": {
    "mobilePanel": "lp-popover-panel p-1 scroll-py-1 scrollbar-thin scrollbar-thumb-base-light scrollbar-track-transparent max-h-[min(30rem,68vh)] min-w-64 overflow-y-auto rounded-md bg-surface shadow-lg outline outline-base-light/50"
  },
  "message": "w-full sm:text-sm italic rounded-md px-3 py-2 outline-kind-default bg-kind-bg",
  "messages": {
    "sidebarEmpty": "px-6 py-4 text-sm italic text-base-medium",
    "empty": {
      "container": "flex flex-1 flex-col items-center justify-center gap-2 py-12 px-4 text-center",
      "title": "text-base font-semibold text-base-dark",
      "body": "max-w-sm text-sm text-base-medium",
      "action": "mt-2 inline-flex cursor-pointer items-center gap-1.5 rounded-md bg-user-solid px-4 py-2 text-sm font-semibold text-white shadow-sm hover:bg-user-solid-hover focus-visible:bg-user-solid-hover focus-visible:outline-2 focus-visible:outline-offset-0 focus-visible:outline-user-dark"
    }
  },
  "modal": {
    "wrapper": "lp-modal",
    "content": "bg-surface border border-base-light/40 rounded-lg shadow-xl max-w-4xl max-h-[90dvh] overflow-y-auto overscroll-contain relative",
    "header": "sticky top-0 z-10 bg-surface border-b border-base-light/50 px-6 py-4 flex justify-between items-center",
    "actions": "flex flex-row gap-3"
  },
  "radio": {
    "default": "form-input order-first size-4 shrink-0 appearance-none rounded-full",
    "fieldset": {
      "grid": "grid grid-cols-[repeat(auto-fit,minmax(80px,1fr))] gap-x-4 gap-y-2 sm:text-sm",
      "row": "flex flex-row items-center gap-4 sm:text-sm font-semibold",
      "column": "flex flex-col gap-1 sm:text-sm font-semibold"
    },
    "label": "flex items-center gap-2 font-semibold sm:text-sm text-base-dark"
  },
  "section": "border border-base-light/60 rounded-md p-3 sm:p-4 bg-surface w-full",
  "select": {
    "wrapper": "grid grid-cols-1 h-10",
    "default": "form-input col-start-1 row-start-1 h-10 w-full appearance-none rounded-md py-1.25 pr-8 pl-3 sm:text-sm placeholder:text-base-medium",
    "icon": "select-icon pointer-events-none col-start-1 row-start-1 mr-2.5 self-center justify-self-end z-25 text-base-medium",
    "button": "select-button form-input group/toggle flex h-10 min-w-0 w-full flex-1 flex-row items-center gap-2 rounded-md px-3 text-left sm:text-sm font-semibold disabled:pointer-events-none",
    "heading": "select-heading flex min-h-6 items-center gap-1.5 sm:text-sm font-semibold leading-none text-base-dark mb-1",
    "label": "min-w-0 flex-1 truncate text-left",
    "row": "flex w-full items-center gap-2",
    "expandIndicator": "ml-auto shrink-0 text-base-medium transition-transform duration-150 group-aria-expanded/toggle:rotate-180"
  },
  "signature": {
    "pad": "relative rounded-md w-full h-40 bg-white text-slate-900 [color-scheme:light] outline-base-light outline",
    "reset": "absolute top-2 left-2 px-2 py-1 text-base sm:text-sm border rounded shadow-sm bg-white text-slate-800 border-slate-300 hover:bg-delete-solid hover:text-white"
  },
  "table": {
    "thead": {
      "th": "group/header max-w-48 gap-2 truncate py-2.5 px-3 text-left font-medium data-[active=false]:border-b data-[active=false]:border-base-light/70",
      "actionCell": "sticky right-0 z-20 w-px min-w-px max-w-px p-0 align-top overflow-visible",
      "actions": "absolute top-1/2 right-0 z-20 m-0 grid -translate-y-1/2 place-items-center",
      "actionButton": "grid size-7 place-items-center rounded-md bg-surface text-kind-default outline-offset-0 transition-colors duration-100 hover:text-kind-dark hover:outline-2 hover:outline-kind-default focus-visible:text-kind-dark focus-visible:outline-2 focus-visible:outline-kind-default",
      "actionIcon": "embedded-table-action-icon",
      "expandButton": "group/toggle action-icon-button table-expand-toggle cursor-pointer transition-colors duration-100 hover:bg-surface-raised"
    },
    "cell": {
      "action": "w-px px-3 py-2.5 text-right text-lg font-medium whitespace-nowrap",
      "compact": {
        "th": "group/header w-36 min-w-32 max-w-44 py-2.5 px-3 text-left font-medium leading-snug whitespace-nowrap data-[active=false]:border-b data-[active=false]:border-base-light/70"
      }
    },
    "visibility": {
      "popover": "table-visibility-popover"
    },
    "filters": {
      "title": "font-semibold align-middle group-data-[sorting=true]/header:text-kind-dark",
      "bar": "p-3 border-t border-base-light/50 bg-kind-bg",
      "barLabel": "text-xs font-semibold uppercase tracking-wide text-base-medium",
      "panel": "mt-0.5 mb-2 flex flex-col gap-2 rounded-md border border-kind-light bg-surface/90 p-2.5 shadow-xs",
      "option": "table-sort-option inline-flex cursor-pointer items-center gap-2 rounded-md border border-base-light/60 bg-surface px-3 py-1.5 text-sm font-medium text-base-dark transition-colors",
      "icon": {
        "container": "ml-1.5 inline-grid align-middle text-base-medium",
        "active": "[grid-area:1/1] group-data-[sorting=true]/header:invisible hover:text-kind-default",
        "inactive": "[grid-area:1/1] invisible text-kind-default group-data-[sorting=true]/header:visible hover:text-delete-default"
      }
    },
    "editStatus": "table-edit-status hidden sm:inline-flex items-center text-xs font-semibold text-project-dark whitespace-nowrap",
    "loading": {
      "cell": "py-4 text-center text-sm italic text-base-medium"
    },
    "backToTop": "table-back-to-top fixed right-4 z-40 inline-grid size-10 cursor-pointer place-items-center rounded-full border border-base-light/70 bg-surface/95 text-base-dark shadow-md backdrop-blur-xs hover:border-kind-default hover:bg-kind-bg hover:text-kind-dark focus-visible:border-kind-default focus-visible:bg-kind-bg focus-visible:text-kind-dark focus-visible:outline-2 focus-visible:outline-offset-0 focus-visible:outline-kind-default",
    "continuation": {
      "bar": "flex flex-wrap items-center justify-between gap-3 px-4 py-3 text-xs text-base-medium sm:px-1",
      "status": "font-medium tabular-nums text-base-medium",
      "actions": "inline-flex flex-wrap items-center gap-2",
      "button": "inline-flex h-8 cursor-pointer items-center justify-center rounded-md border border-base-light/80 bg-surface px-3 text-xs font-medium text-base-dark shadow-2xs transition-colors hover:border-base-medium hover:bg-base-bg focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-kind-default disabled:pointer-events-none disabled:opacity-40",
      "link": "inline-flex h-8 cursor-pointer items-center justify-center rounded-md px-2.5 text-xs font-medium text-base-medium transition-colors hover:bg-surface-raised hover:text-base-dark focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-kind-default disabled:pointer-events-none disabled:opacity-40",
      "error": "w-full text-left text-xs font-medium text-delete-default"
    },
    "aggregation": {
      "tfoot": "table-aggregation-foot",
      "cell": "table-aggregation-cell px-3 py-2 text-left align-middle whitespace-nowrap",
      "trigger": "table-aggregation-trigger inline-flex max-w-full cursor-pointer items-center gap-1.5 rounded-md px-1.5 py-1 text-xs font-medium text-base-medium transition-colors hover:bg-base-bg hover:text-base-dark focus-visible:outline-2 focus-visible:outline-offset-1 focus-visible:outline-kind-default",
      "label": "text-[11px] font-medium text-base-medium",
      "value": "font-semibold tabular-nums text-base-dark",
      "scopeBadge": "table-aggregation-scope inline-block text-[11px] font-medium tabular-nums text-base-medium",
      "popover": "table-aggregation-popover",
      "menuHeading": "mb-1.5 px-2 text-xs font-semibold uppercase tracking-wide text-base-medium truncate",
      "menuList": "table-aggregation-menu flex max-h-72 flex-col gap-0.5 overflow-y-auto",
      "menuItem": "table-aggregation-item flex w-full cursor-pointer items-center gap-2 rounded-md px-2 py-1.5 text-left text-sm text-base-dark transition-colors hover:bg-base-bg focus-visible:bg-base-bg focus-visible:outline-2 focus-visible:outline-offset-[-2px] focus-visible:outline-kind-default",
      "menuSeparator": "my-1 border-0 border-t border-base-light/50",
      "clearAction": "mt-1 flex w-full cursor-pointer items-center justify-center rounded-md border-t border-base-light/50 px-2 pt-2 pb-1 text-xs font-medium text-base-medium transition-colors hover:text-delete-default focus-visible:outline-2 focus-visible:outline-offset-[-2px] focus-visible:outline-kind-default"
    },
    "history": {
      "periodButton": "history-period-button inline-flex h-8 cursor-pointer items-center justify-center rounded px-2.5 text-xs font-medium text-base-medium transition-colors hover:text-base-dark focus-visible:outline-2 focus-visible:outline-offset-1 focus-visible:outline-task-default",
      "currentBadge": "inline-flex w-fit items-center rounded-md bg-surface px-2 py-0.5 text-xs font-semibold leading-4 text-task-dark ring-1 ring-inset ring-task-light",
      "chartChip": "history-chart-chip inline-flex h-8 cursor-pointer items-center gap-1.5 rounded-md border border-base-light/75 bg-surface px-2.5 text-xs font-medium text-base-medium transition-colors hover:border-base-medium hover:text-base-dark focus-visible:outline-2 focus-visible:outline-offset-1 focus-visible:outline-task-default",
      "chartSvg": "history-chart-svg block w-full select-none overflow-visible",
      "chartTooltip": "history-chart-tooltip pointer-events-none absolute z-20 min-w-36 max-w-60 rounded-md border border-base-light/80 bg-surface/95 px-2.5 py-2 text-xs text-base-dark shadow-md backdrop-blur-xs"
    }
  },
  "task": {
    "rename": {
      "form": "flex min-w-0 max-w-full flex-row items-center",
      "input": "w-80 max-w-full -mb-px border-b border-dashed border-base-medium bg-transparent p-0 text-base font-medium leading-relaxed text-base-dark focus:border-task-default focus:outline-none"
    },
    "schedule": {
      "root": "lp-schedule flex flex-col gap-4",
      "seg": "lp-schedule-seg",
      "segOption": "lp-schedule-seg-option",
      "srInput": "lp-schedule-sr-input",
      "sub": "lp-schedule-sub",
      "days": "lp-schedule-days",
      "day": "lp-schedule-day"
    },
    "home": {
      "complete": "mt-0.5 grid size-5 shrink-0 place-items-center",
      "group": "text-sm font-semibold italic px-3 py-2 due-date",
      "item": "flex flex-col my-2 pt-1",
      "header": "flex flex-col px-3 text-sm font-semibold",
      "details": "grid grid-cols-[minmax(0,1fr)_auto] items-start gap-2 w-full",
      "title": "flex min-w-0 items-start gap-2 font-semibold text-base leading-relaxed",
      "snooze": "home-task-snooze mt-px grid size-6 place-items-center rounded-md text-kind-default",
      "notification": "text-sm italic border rounded-md w-fit px-3 py-2 mx-3 mt-3 empty:hidden text-delete-default border-delete-default"
    }
  },
  "textarea": "form-input block w-full rounded-md px-3 py-2 text-base font-normal placeholder:text-base-medium sm:text-sm",
  "toggle": {
    "container": "group/toggle action-icon-button transition-colors duration-100 group-data-[visible=true]/form:shadow-sm group-data-[visible=true]/form:bg-surface-raised hover:bg-surface-raised shrink-0",
    "icon": {
      "active": "invisible group-data-[active=false]/toggle:group-hover/toggle:visible group-data-[active=true]/toggle:group-[:not(:hover)]/toggle:visible",
      "inactive": "invisible group-data-[active=true]/toggle:group-hover/toggle:visible group-data-[active=false]/toggle:group-[:not(:hover)]/toggle:visible",
      "enabled": "text-kind-default invisible group-data-[active=true]/toggle:visible"
    }
  },
  "upload": {
    "options": "outline rounded-md px-4 pb-4 flex flex-col gap-4 bg-surface outline-base-light",
    "processing": "pt-4 border-t border-base-light/50 flex flex-col gap-2 bg-surface",
    "contextRow": "flex flex-col sm:flex-row gap-3",
    "header": "text-lg font-bold pt-2 pb-1 text-kind-default",
    "dropzone": "relative flex min-h-24 w-full cursor-pointer select-none flex-col items-center justify-center gap-2 rounded-md border-2 border-dashed border-base-light bg-surface p-3 text-center text-sm text-base-medium italic transition-colors hover:border-kind-default hover:bg-kind-bg",
    "chip": "not-italic inline-flex cursor-pointer items-center gap-1 rounded-md border border-base-light/60 bg-surface/90 px-2.5 py-1 text-xs font-semibold text-base-default shadow-xs backdrop-blur-xs transition-colors hover:border-kind-default hover:bg-kind-bg hover:text-kind-dark focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-kind-default"
  },
  "page": {
    "rename": {
      "form": "inline-flex min-w-0 max-w-full flex-row items-center align-baseline",
      "input": "w-80 max-w-full -mb-px border-b border-dashed border-base-medium bg-transparent p-0 font-bold text-base-dark focus:border-page-default focus:outline-none"
    },
    "description": {
      "editor": "mt-4 flex w-full flex-col gap-2",
      "input": "form-input block w-full resize-none overflow-y-auto rounded-md px-4 py-3 text-sm disabled:opacity-60",
      "actions": "flex flex-row items-center justify-between gap-2",
      "buttons": "ml-auto flex flex-row items-center gap-1.5",
      "remove": "cursor-pointer rounded px-2.5 py-1 text-xs font-medium text-base-medium transition-colors hover:bg-base-bg hover:text-delete-default focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-delete-default disabled:pointer-events-none disabled:opacity-50",
      "cancel": "cursor-pointer rounded px-2.5 py-1 text-xs font-medium text-base-dark transition-colors hover:bg-base-bg focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-kind-default disabled:pointer-events-none disabled:opacity-50",
      "save": "inline-flex cursor-pointer items-center justify-center rounded bg-kind-solid px-3 py-1 text-xs font-semibold text-white transition-colors hover:bg-kind-solid-hover focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-kind-default disabled:pointer-events-none disabled:opacity-50"
    }
  },
  "category": {
    "defaultForm": {
      "editor": "mt-4 flex w-full max-w-md flex-col gap-2"
    }
  },
  "filterBar": {
    "icon": "icon-sm text-base-medium",
    "saveButton": "lp-filter-control inline-flex min-h-7 cursor-pointer items-center gap-1 rounded-md border border-kind-light bg-surface px-2.5 py-1 text-xs font-semibold text-kind-dark transition-colors hover:bg-kind-bg disabled:pointer-events-none disabled:opacity-50",
    "clearButton": "lp-filter-control inline-flex min-h-7 cursor-pointer items-center rounded-md px-2 py-1 text-xs font-medium text-base-medium transition-colors hover:bg-surface-raised hover:text-base-dark disabled:pointer-events-none disabled:opacity-50",
    "chip": "lp-filter-chip",
    "chipRemove": "ml-1.5 -my-1 inline-grid w-7 self-stretch cursor-pointer place-items-center border-l border-kind-light pr-px text-base-medium transition-colors hover:bg-delete-bg hover:text-delete-default focus-visible:bg-delete-bg focus-visible:text-delete-default focus-visible:outline-none",
    "searchInput": "form-input w-full rounded-md px-2.5 py-1.5 text-sm",
    "sectionHeading": "px-2 pt-1.5 pb-0.5 text-xs font-semibold uppercase tracking-wide text-base-medium",
    "fieldList": "flex max-h-64 flex-col gap-0.5 overflow-y-auto",
    "fieldOption": "flex w-full cursor-pointer items-center gap-2 rounded-sm px-2 py-1.5 text-left text-sm text-base-dark transition-colors hover:bg-base-bg focus-visible:bg-base-bg focus-visible:outline-none",
    "stepHeader": "flex items-center justify-between gap-2 border-b border-base-light/60 pb-2",
    "backButton": "-ml-1.5 inline-flex cursor-pointer items-center gap-1 rounded-sm px-1.5 py-0.5 text-xs font-medium text-base-medium transition-colors hover:bg-base-bg hover:text-base-dark",
    "stepBody": "filter-popover-form flex flex-col gap-3",
    "error": "rounded-md bg-delete-bg px-2.5 py-1.5 text-xs font-medium text-delete-dark",
    "empty": "px-2.5 py-2 text-sm italic text-base-medium",
    "savedRow": "flex flex-col gap-2 px-2.5 pt-2.5 pb-3.5 transition-colors hover:bg-base-bg first:rounded-t-sm last:rounded-b-sm",
    "savedApply": "flex w-full min-w-0 flex-1 cursor-pointer flex-wrap items-center gap-1.5 text-left",
    "savedDelete": "group/toggle action-icon-button size-7 shrink-0 cursor-pointer transition-colors duration-100 hover:bg-surface-raised"
  }
};
export { STYLES };