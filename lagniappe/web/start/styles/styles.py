# This file is auto-generated. Do not edit manually.
STYLES = {
	"attributes": {
		"container": "flex flex-row items-center gap-2 flex-wrap",
		"button": "font-semibold pl-2 pr-3 py-2 flex items-center rounded-md gap-1 border text-base-dark bg-surface border-base-light/50",
		"icon": "text-kind-default",
		"iconStack": "grid shrink-0",
		"form": "font-semibold pl-2 pr-3 py-2 flex items-center rounded-md gap-1 outline outline-form-light/70 bg-form-bg/70 text-form-default hover:bg-surface-raised hover:outline-form-default focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-form-default data-[selected=false]:opacity-50 data-[selected=true]:bg-surface-raised data-[selected=true]:outline-2 data-[selected=true]:outline-form-default"
	},
	"badge": {
		"builder": "ring-kind-light inline-flex items-center gap-1.5 rounded-md bg-surface py-1 pr-2.5 pl-2 text-sm/6 font-medium whitespace-nowrap text-base-default ring ring-inset sm:text-xs/5",
		"default": "lp-badge ring-kind-light inline-flex min-w-0 max-w-full items-center gap-1 overflow-hidden rounded-md bg-surface py-1 pl-2 pr-2.5 text-sm/6 font-medium whitespace-nowrap text-kind-default ring ring-inset",
		"compact": "lp-badge ring-kind-light inline-flex min-w-0 max-w-full items-center gap-1 overflow-hidden rounded-md bg-kind-bg px-2 py-0.5 text-xs/5 font-semibold whitespace-nowrap text-kind-default ring ring-inset",
		"neutral": "lp-badge inline-flex min-w-0 max-w-full items-center gap-1 overflow-hidden rounded-md bg-base-bg px-2 py-0.5 text-xs/5 font-medium whitespace-nowrap text-base-medium ring-1 ring-inset ring-base-light/60",
		"count": "lp-badge inline-flex min-w-5 items-center justify-center rounded-md bg-kind-solid px-1.5 py-0.5 text-xs/4 font-bold tabular-nums text-white",
		"icon": "icon-base text-kind-default"
	},
	"builder": {
		"view": "group/builder mx-auto hidden max-w-7xl flex-col gap-6 px-4 sm:px-0 lg:flex",
		"workspace": "flex flex-row justify-center gap-8",
		"component": "text-base flex cursor-move flex-row items-center gap-2.5 rounded-md bg-form-bg px-3 py-1 font-semibold text-base-dark shadow-sm outline outline-form-default hover:bg-form-light/50 hover:outline-2 hover:outline-form-dark",
		"header": {
			"model": "flex flex-row items-center justify-between gap-4 pb-4 border-b border-base-light/50 text-base-dark",
			"controls": "builder-header-controls flex shrink-0 flex-row items-center gap-2.5",
			"side": "builder-column-header h-8 flex flex-row justify-between items-center text-base-dark gap-4 mb-4 text-base font-bold"
		},
		"save": "builder-save-button inline-flex h-7 shrink-0 items-center gap-1.5 rounded-md text-sm font-semibold transition-colors duration-100 focus:outline-none focus-visible:outline-2 focus-visible:outline-offset-2",
		"panels": {
			"model": "group/model mb-4 flex min-h-75 flex-col gap-4 rounded-lg p-4 outline-2 outline-form-default outline-dashed",
			"default": "mb-4 flex flex-col gap-4 rounded-lg px-4 pt-4 pb-5 outline-2 outline-form-default",
			"preview": "outline-2 p-6 rounded-lg flex flex-col gap-6 w-full outline-form-default bg-form-bg"
		},
		"name": "border-b border-dashed focus:outline-none w-80 max-w-full bg-transparent border-base-medium focus:border-form-default",
		"switch": {
			"label": "builder-preview-label inline-flex shrink-0 cursor-pointer items-center gap-2 text-sm font-semibold text-base-default select-none",
			"container": "relative inline-flex h-6 w-11 shrink-0 rounded-full border-2 border-form-light bg-form-bg transition-colors ease-in-out focus:outline-none hover:border-form-dark focus-visible:border-form-dark focus-visible:outline-2 focus-visible:outline-solid focus-visible:outline-offset-2 focus-visible:outline-form-dark data-[active=true]:border-form-solid data-[active=true]:bg-form-solid",
			"toggle": "pointer-events-none h-5 w-5 transform rounded-full bg-white shadow-sm transition duration-200 ease-in-out grid place-items-center group-data-[active=true]/toggle:translate-x-5"
		},
		"model": "form-element rounded-md bg-base-bg p-2 text-sm data-[selected=true]:outline-2 data-[selected=true]:outline-kind-default",
		"generate": "flex grow flex-row items-center gap-3 rounded-md bg-kind-bg px-3 py-1.5 text-base font-semibold text-base-dark shadow-sm outline outline-kind-default hover:bg-kind-light/50 hover:outline-2 hover:outline-kind-dark",
		"sections": {
			"side": "p-1 basis-1/4 lg:sticky lg:top-20 self-start max-h-[calc(100vh-6rem)] overflow-y-auto group-data-[expanded=true]/builder:hidden",
			"main": "p-1 basis-1/2 justify-self-center group-data-[expanded=true]/builder:basis-2/3"
		},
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
		"autofill": "inline-flex min-h-11 w-11 shrink-0 items-center justify-center rounded-md bg-surface px-0 py-1.5 text-base font-semibold text-kind-default shadow-xs sm:min-h-0 sm:w-full sm:grow sm:basis-1/2 sm:px-3 action-button-secondary",
		"actionRow": "flex flex-row gap-2 sm:gap-3",
		"compactCancel": "inline-flex min-h-11 w-11 shrink-0 items-center justify-center rounded-md bg-surface px-0 py-1.5 text-base font-semibold text-kind-default shadow-xs sm:min-h-0 sm:w-10 action-button-secondary",
		"close": "ml-2 shrink-0 min-h-9 text-center text-sm sm:text-base rounded-md px-3 py-1 font-semibold border border-base-light bg-surface text-base-dark shadow-xs transition-colors hover:bg-base-bg hover:border-base-medium focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-base-medium",
		"group": "flex flex-col sm:flex-row gap-3"
	},
	"card": {
		"secondary": "group w-full border-base-light/50 bg-surface sm:block sm:basis-1/3 sm:rounded-lg sm:border sm:shadow-sm shrink-0",
		"image": "group w-full sm:block sm:basis-1/3 sm:rounded-lg shrink-0",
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
		"cards": "flex flex-row flex-wrap items-start sm:flex-nowrap sm:gap-4 lg:gap-8",
		"tabIcon": "relative inline-grid place-items-center text-kind-default hover:text-kind-dark tab-icon",
		"name": {
			"wrapper": "min-w-0",
			"parent": "inline-block max-w-full overflow-hidden text-ellipsis align-bottom whitespace-nowrap",
			"separator": "mx-2 text-base-medium",
			"anchor": "min-w-0"
		}
	},
	"form": {
		"default": "group/form flex flex-col gap-6 border-t border-base-light/50 bg-kind-bg px-4 py-4 sm:rounded-b-lg sm:px-6 sm:py-5",
		"tools": "group/form flex flex-col gap-6",
		"login": "max-w-md mx-auto mt-8 p-6 rounded-lg border shadow-sm bg-surface border-base-light/60",
		"submit": {
			"group": "flex flex-col gap-2",
			"buttons": "flex flex-row justify-between gap-2"
		},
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
		"restriction": "flex flex-row items-center justify-between gap-2.5 rounded-md border border-base-light/40 bg-base-bg/50 px-3 py-2",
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
	"help": {
		"content": "html-content help-content text-base-dark break-words",
		"pill": "text-xs px-2.5 py-1 rounded border border-base-light/50 bg-surface text-base-dark hover:border-page-default/60 hover:bg-page-bg/50 transition-colors focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-page-default"
	},
	"home": {
		"card": {
			"item": "flex flex-row items-start justify-between gap-2 px-3 py-2 text-base font-semibold hover:bg-kind-bg group/item",
			"list": "bg-surface rounded-md outline-2 outline-kind-default",
			"title": "min-w-0 flex-1 break-words [overflow-wrap:anywhere]",
			"actions": "flex shrink-0 flex-row items-center gap-1 max-sm:-my-0.5"
		},
		"column": "flex flex-col gap-4 sm:gap-6 lg:gap-8",
		"count": "font-bold ml-auto text-kind-default",
		"loading": "ml-auto hidden items-center justify-center text-kind-default group-data-[loading=true]/list-toggle:flex",
		"create": "grid w-fit place-items-center flex-row items-center gap-2 rounded-md bg-surface hover:bg-kind-bg px-3 py-1.5 font-semibold text-base-dark shadow-sm outline focus-visible:outline-kind-default hover:outline-kind-default outline-base-light/50 hover:outline-2 focus-visible:outline-2",
		"component": "flex flex-col gap-4 group",
		"form": "home-form group/form flex flex-col gap-5 rounded-md bg-kind-bg p-3 sm:p-4 border-2 border-kind-light",
		"generate": "home-generate-button flex w-full min-w-0 flex-row items-center justify-center gap-2 rounded-md bg-surface p-2 px-3 font-semibold text-kind-default shadow-sm sm:grow data-[active=true]:bg-kind-solid data-[active=true]:text-white",
		"reportFilterSeg": "lp-report-seg",
		"reportFilter": "lp-report-seg-option",
		"reportFilterInput": "lp-report-sr-input",
		"reportList": "rounded-md bg-surface border border-base-light/60 text-base-dark",
		"reportClear": "flex w-full items-center gap-2 rounded-t-md border-b border-base-light/50 bg-base-bg px-3 py-2 text-left text-sm font-semibold text-delete-default hover:bg-delete-bg focus-visible:outline-2 focus-visible:outline-delete-default",
		"ingress": {
			"details": "flex flex-col gap-1 text-sm px-3 pb-2",
			"item": "group/item"
		},
		"pagination": {
			"container": "flex flex-row items-center",
			"button": "grow py-2 text-center hover:bg-kind-bg text-kind-default hover:text-kind-dark"
		},
		"section": "border-b border-base-light/50 flex flex-col gap-4 p-4 bg-base-bg sm:rounded-md sm:border sm:shadow-sm",
		"toggle": "flex w-full flex-row items-center gap-2 rounded-md bg-surface hover:bg-kind-bg px-2.5 py-1.5 font-semibold text-base-dark shadow-sm outline focus-visible:outline-kind-default hover:outline-kind-default outline-base-light/50 hover:outline-2 focus-visible:outline-2 group/toggle",
		"toggleLabel": "flex min-w-0 flex-1 items-center gap-2 text-left",
		"listToggle": "flex w-full flex-row items-center gap-2 rounded-md bg-surface hover:bg-kind-bg px-2.5 py-1.5 font-semibold text-base-dark shadow-sm outline focus-visible:outline-kind-default hover:outline-kind-default outline-base-light/50 hover:outline-2 focus-visible:outline-2 group/list-toggle group/toggle",
		"expandIndicator": "shrink-0 text-base-medium transition-transform duration-150 motion-reduce:transition-none group-aria-expanded/toggle:rotate-180",
		"linkIndicator": "shrink-0 text-base-medium",
		"taskFeedback": "flex flex-wrap sm:flex-nowrap items-center gap-2 rounded-md border border-kind-light bg-kind-bg px-3 py-2 text-sm text-base-dark",
		"taskFeedbackLink": "shrink-0 font-semibold text-kind-dark hover:underline focus-visible:underline",
		"taskFeedbackDismiss": "relative grid size-7 shrink-0 cursor-pointer place-items-center rounded-md text-delete-default transition-colors duration-100 hover:bg-delete-bg hover:outline-2 hover:outline-delete-default focus-visible:bg-delete-bg focus-visible:outline-2 focus-visible:outline-delete-default sm:size-6 max-sm:after:content-[''] max-sm:after:absolute max-sm:after:-inset-1",
		"view": "grid grid-cols-1 md:grid-cols-2 gap-0 sm:gap-6 lg:gap-8 w-full p-0 sm:pt-6 lg:pt-8 sm:px-6 lg:px-8 mx-auto max-w-7xl"
	},
	"note": {
		"section": "page-note-section mt-4 flex flex-col gap-4",
		"form": {
			"home": "group/form flex flex-col gap-5 rounded-md bg-note-bg p-4 outline-2 outline-note-default shadow-sm",
			"page": "group/form flex w-full flex-col gap-5 rounded-md bg-note-bg p-4 outline-2 outline-note-default shadow-sm sm:p-5"
		},
		"textarea": {
			"home": "min-h-24 resize-y bg-surface/80",
			"page": "min-h-36 resize-y bg-surface/80"
		},
		"list": {
			"home": "flex flex-col gap-3",
			"page": "flex flex-col gap-3 data-[visible=false]:hidden"
		},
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
		"metaIcon": "note-meta-icon",
		"promoteChip": "lp-badge ring-kind-light inline-flex min-w-0 max-w-full cursor-pointer items-center gap-1 overflow-hidden rounded-md bg-surface py-0.5 pl-1.5 pr-2.5 text-xs/5 font-semibold whitespace-nowrap text-kind-default ring ring-inset transition-colors hover:bg-kind-bg focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-kind-default",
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
		"header": {
			"iconContext": "index-header-icon-context"
		},
		"mobile": {
			"controls": "rounded-md border border-kind-light bg-kind-bg p-3 text-base flex flex-col font-semibold mt-4",
			"header": "flex flex-row items-center justify-between gap-3 border-b border-base-light/40 pb-2 mb-0.5 text-xs font-semibold uppercase tracking-wide text-base-medium",
			"row": "flex flex-row items-center justify-between gap-3 py-1.5 group/form",
			"status": "inline-flex items-center rounded-md border border-kind-light bg-surface/90 px-2 py-0.5 text-xs font-medium text-kind-dark",
			"unchecked": "text-base-medium invisible group-data-[active=false]/toggle:visible"
		},
		"tools": {
			"dropdown": {
				"toggle": "rounded-md px-2 py-1.5 font-semibold text-kind-default hover:bg-surface-raised hover:text-kind-dark text-right",
				"panel": "outline-kind-light absolute z-101 flex min-w-37.5 flex-col gap-1 rounded-md outline-2 bg-kind-bg p-1 shadow-lg"
			},
			"selector": {
				"container": "flex flex-col gap-2",
				"show": "flex w-full items-center justify-between gap-3 rounded-lg border border-base-light/70 bg-surface px-3.5 py-2.5 text-left font-semibold text-base-dark transition-colors hover:border-user-default/60 hover:bg-user-bg/40 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-user-default loader"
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
	"layout": {
		"contentView": "mx-auto max-w-7xl px-4 sm:px-0",
		"view": {
			"header": "pt-4 lg:pt-6 bg-canvas sm:border-none px-4 sm:px-0",
			"title": "grid grid-cols-[minmax(0,1fr)_auto] items-start gap-4 font-semibold text-xl"
		},
		"body": "h-full bg-canvas font-sans",
		"main": "min-h-full pt-16 pb-16 text-base-dark px-0 sm:px-6 lg:px-8 max-w-7xl mx-auto",
		"nav": {
			"mobile": "group/nav flex flex-row items-center justify-between gap-2 border-y border-base-light/50 bg-base-bg pr-4 py-1 text-lg",
			"flipper": "relative inline-grid min-w-8 min-h-9 place-items-center text-kind-default sm:hidden text-lg",
			"group": "flex flex-row items-center",
			"header": "min-h-8 gap-2 flex min-w-0 flex-1 flex-row items-center justify-start",
			"title": "layout-nav-title gap-2 flex w-full flex-row items-center justify-between pl-4 py-3 sm:px-6 sm:py-5 text-lg font-semibold",
			"toggles": "flex flex-row items-center gap-1 pl-0.5 sm:gap-3 sm:pl-2 slide-left",
			"adminToggles": "flex flex-row items-center gap-1 pl-0.5 sm:gap-3 sm:pl-2 slide-left",
			"card": "flex flex-row items-center"
		}
	},
	"link": {
		"default": "focus-visible:outline-none focus-visible:underline link-default",
		"emphasized": "focus-visible:outline-none focus-visible:underline link-default font-semibold",
		"title": "font-semibold focus-visible:underline link-title",
		"alternate": "text-sm"
	},
	"list": {
		"container": "-mt-px divide-y divide-base-light/50 border-t border-base-light/50",
		"itemHeader": "flex flex-row items-center justify-between gap-2 p-4 text-base font-medium sm:px-6",
		"links": {
			"container": "grid w-full grid-cols-1 grid-rows-2 border-t border-base-light/50 sm:grid-cols-2 sm:grid-rows-1 sm:divide-x sm:divide-base-light/50",
			"item": "group/item flex flex-row items-center justify-between gap-2 px-4 py-2 text-sm font-semibold hover:bg-kind-bg sm:px-6 sm:py-3"
		}
	},
	"error": {
		"debug": {
			"section": "error-debug-section",
			"content": "error-debug-content",
			"badge": {
				"base": "error-debug-badge",
				"error": "error-debug-badge-error",
				"request": "error-debug-badge-request",
				"entity": "error-debug-badge-entity"
			},
			"type": "error-debug-type",
			"timestamp": "error-debug-timestamp"
		}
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
	"login": {
		"heading": "text-center mb-6 text-2xl font-semibold text-base-dark",
		"subheading": "text-center mb-3 text-lg font-semibold text-base-dark",
		"guidance": "text-center mb-5 text-sm leading-6 text-base-medium",
		"error": "border px-4 py-3 rounded-md mb-4 hidden bg-delete-bg border-delete-default text-delete-default",
		"success": "border px-4 py-3 rounded-md mb-4 hidden bg-kind-bg border-kind-default text-kind-default"
	},
	"manual": {
		"exampleChoice": "flex h-full min-h-11 cursor-pointer items-center justify-center gap-1.5 rounded-md px-2 py-1 text-center font-semibold leading-tight text-base-default hover:bg-surface/70 peer-checked:bg-surface peer-checked:text-page-dark peer-checked:shadow-sm peer-checked:ring-1 peer-checked:ring-page-default peer-focus-visible:outline-2 peer-focus-visible:outline-offset-2 peer-focus-visible:outline-page-default",
		"button": "flex grow flex-row items-center justify-center gap-2 rounded-md bg-kind-solid px-3 py-1.5 text-base font-semibold text-white shadow-sm",
		"codeShell": "bg-code border border-base-light/25 rounded-lg my-2.5 w-full min-w-0 max-w-full overflow-hidden",
		"codeSingle": "flex items-center justify-between gap-2 px-3 py-2",
		"codeInline": "text-code-ink font-mono text-sm min-w-0 flex-1 overflow-x-auto whitespace-pre py-1",
		"codeToolbar": "flex justify-end px-2 pt-2",
		"copyButton": "min-h-9 min-w-9 rounded-md border border-code-ink/30 px-2 py-1 text-xs font-semibold text-code-ink hover:bg-code-ink/15 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-code-ink sm:min-h-0 sm:min-w-0",
		"code": "text-code-ink px-4 pb-4 pt-2 font-mono text-sm block w-full min-w-0 max-w-full overflow-x-auto whitespace-pre",
		"mobilePanel": "lp-popover-panel p-1 scroll-py-1 scrollbar-thin scrollbar-thumb-base-light scrollbar-track-transparent max-h-[min(30rem,68vh)] min-w-64 overflow-y-auto rounded-md bg-surface shadow-lg outline outline-base-light/50",
		"content": "rounded-lg shadow-sm w-full border bg-surface border-base-light/50 p-4 sm:p-6 lg:p-8",
		"heading": "flex items-center gap-3 text-xl sm:text-2xl font-semibold text-base-dark mb-4",
		"conceptTitle": "flex items-center gap-2.5 text-lg font-semibold mb-2",
		"navButton": "flex items-center gap-3 rounded-md px-3 py-1.5 font-semibold shadow-sm outline w-full focus-visible:outline-2 hover:outline-2 bg-surface hover:bg-page-bg outline-base-light text-base-dark focus-visible:outline-page-default hover:outline-page-default data-[active=true]:bg-page-bg data-[active=true]:outline-2 data-[active=true]:outline-page-default data-[active=true]:text-page-dark"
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
	"files": {
		"empty": {
			"container": "flex flex-1 flex-col items-center justify-center gap-2 py-12 px-4 text-center",
			"title": "text-base font-semibold text-base-dark",
			"body": "max-w-sm text-sm text-base-medium",
			"action": "mt-2 inline-flex cursor-pointer items-center gap-1.5 rounded-md bg-kind-solid px-4 py-2 text-sm font-semibold text-white shadow-sm hover:bg-kind-solid-hover focus-visible:bg-kind-solid-hover focus-visible:outline-2 focus-visible:outline-offset-0 focus-visible:outline-kind-dark"
		}
	},
	"modal": {
		"wrapper": "lp-modal",
		"content": "bg-surface border border-base-light/40 rounded-lg shadow-xl max-w-4xl max-h-[90dvh] overflow-y-auto overscroll-contain relative",
		"header": "sticky top-0 z-10 bg-surface border-b border-base-light/50 px-6 py-4 flex justify-between items-center",
		"dialog": "bg-surface border border-base-light/40 rounded-lg shadow-xl w-[min(56rem,calc(100dvw-2rem))] max-w-full max-h-[90dvh] flex flex-col overflow-hidden relative",
		"dialogHeader": "shrink-0 bg-surface border-b border-base-light/50 px-4 py-3.5 sm:px-6 sm:py-4 flex justify-between items-center gap-3",
		"dialogBody": "min-h-0 min-w-0 flex-1 overflow-y-auto overscroll-contain p-4 sm:p-6",
		"actions": "flex flex-row gap-3"
	},
	"nav": {
		"button": "action-icon-button size-7 transition-colors duration-100",
		"mobileButton": "action-icon-button size-7 transition-colors duration-100 mobile",
		"desktopButton": "action-icon-button size-7 transition-colors duration-100 desktop",
		"bar": {
			"wrapper": "fixed top-0 z-50 w-full bg-nav border-b border-nav-border",
			"contents": "mx-auto px-4 sm:px-6 lg:px-8 flex h-16 items-center justify-between w-full"
		},
		"link": "inline-grid size-9 place-items-center shrink-0 focus-visible:outline-2 hover:outline-2 focus-visible:outline-offset-2 hover:outline-offset-2 rounded-full focus-visible:outline-white hover:outline-white",
		"user": "size-8 flex rounded-full items-center justify-center",
		"search": {
			"icon": "nav-search-icon pointer-events-none text-base-medium absolute left-1.5 mr-1 z-10",
			"input": "nav-search-input sm:text-sm rounded-md pl-8 pr-9 sm:pr-7 min-h-9 sm:min-h-0 sm:h-8 w-48 sm:w-64 bg-surface text-base-dark placeholder:text-base-medium ring-1 ring-inset ring-nav-border focus:outline-none",
			"clearButton": "nav-search-clear absolute right-0 sm:right-1 z-10 inline-grid size-9 sm:size-6 cursor-pointer place-items-center rounded-sm text-base-medium transition-colors hover:bg-base-bg hover:text-base-dark focus-visible:outline-2 focus-visible:outline-page-default"
		},
		"menu": {
			"trigger": "group/navmenu inline-flex h-10 shrink-0 cursor-pointer items-center gap-1 rounded-md px-1.5 text-white transition-colors hover:bg-white/15 aria-expanded:bg-white/15 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-white",
			"chevron": "icon-sm text-white/90 transition-transform duration-150 group-aria-expanded/navmenu:rotate-180",
			"panel": "nav-menu-panel w-60 rounded-lg border border-base-light bg-surface p-1.5 shadow-lg",
			"item": "flex w-full cursor-pointer items-center gap-2.5 rounded-md px-2.5 py-2 text-left text-sm font-semibold text-base-dark transition-colors hover:bg-kind-bg hover:text-kind-dark focus-visible:bg-kind-bg focus-visible:text-kind-dark focus-visible:outline-none",
			"divider": "my-1.5 border-t border-base-light/60"
		}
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
	"search": {
		"allFacet": "search-all-facet font-semibold px-3 py-2 flex items-center rounded-md gap-1.5 border text-base-dark bg-surface border-base-light/50 cursor-pointer",
		"facetCount": "rounded-md bg-base-bg px-1.5 py-0.5 text-xs font-semibold tabular-nums text-base-medium",
		"pagination": {
			"footer": "flex flex-row items-center gap-3 border-t border-base-light/50 py-3",
			"summary": "text-xs text-base-medium sm:text-base",
			"navigation": "ml-auto flex flex-row items-center justify-end gap-2 sm:gap-4",
			"button": "inline-flex shrink-0 items-center justify-center gap-1.5 rounded-md bg-kind-solid px-3 py-1.5 text-sm font-semibold text-white shadow-sm"
		}
	},
	"select": {
		"container": "flex flex-col",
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
		"scrollWrapper": "table-scroll-wrapper w-full",
		"default": "w-full table-auto border-collapse divide-y divide-base-light/60 sm:text-sm mt-4",
		"card": "w-full table-auto border-collapse divide-y divide-base-light/60 sm:text-sm",
		"cardWrap": "w-full min-w-0",
		"cardFrame": "min-w-0 overflow-x-auto max-w-full sm:rounded-b-lg sm:border-t sm:border-base-light/50 sm:bg-surface",
		"toolbarButton": "lp-filter-control inline-flex h-7 cursor-pointer items-center gap-1.5 rounded-md border border-base-light/80 bg-surface px-2.5 text-xs font-medium text-base-dark shadow-2xs transition-colors hover:border-base-medium hover:bg-base-bg focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-kind-default",
		"embedded": "w-full table-auto border-collapse divide-y divide-base-light/60 sm:text-sm min-w-max bg-surface",
		"body": "sm:divide-y w-full sm:divide-base-light/50",
		"thead": {
			"default": "sticky top-16 z-30 bg-canvas",
			"embedded": "bg-surface",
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
			"clearAction": "mt-1 flex w-full cursor-pointer items-center justify-center rounded-md border-t border-base-light/50 px-2 pt-2 pb-1 text-xs font-medium text-base-medium transition-colors hover:text-delete-default focus-visible:outline-2 focus-visible:outline-offset-[-2px] focus-visible:outline-kind-default",
			"toggle": "table-summary-toggle"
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
		"actionIconContext": "task-action-icon-context",
		"controlGroup": "task-control-group",
		"buttons": "flex flex-col gap-3",
		"title": "min-w-0 flex-1 leading-relaxed",
		"complete": "order-first mt-0.5 grid size-5 shrink-0 place-items-center self-start",
		"description": "task-description text-sm leading-snug whitespace-pre-wrap [overflow-wrap:anywhere] italic font-normal pl-2.5 pr-1.5 py-0.5 border-l-2 border-base-light min-w-0 w-fit max-w-full rounded-r-sm text-base-medium",
		"quickAdd": {
			"form": "flex flex-row items-center gap-2 border-t border-base-light/50 bg-task-bg px-4 py-3 sm:px-6 sm:py-3.5",
			"input": "form-input h-10 min-w-0 flex-1 rounded-md px-3 py-1.25 text-base sm:text-sm font-normal",
			"submit": "h-10 shrink-0 cursor-pointer rounded-md border border-task-default bg-surface px-4 text-sm font-semibold text-task-default shadow-2xs transition-colors hover:bg-task-solid hover:border-task-solid hover:text-white disabled:border-task-light/75 disabled:text-task-default/65 disabled:pointer-events-none focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-task-default"
		},
		"chip": {
			"editable": "lp-badge task-chip-editable ring-kind-light inline-flex min-w-0 max-w-full cursor-pointer items-center gap-1 overflow-hidden rounded-md bg-surface py-0.5 pl-1.5 pr-2 text-xs/5 font-medium whitespace-nowrap text-kind-default ring ring-inset transition-colors hover:bg-kind-bg focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-kind-default",
			"form": "lp-badge task-chip-form ring-kind-light inline-flex min-w-0 max-w-full cursor-pointer items-center gap-1 overflow-hidden rounded-md bg-kind-bg py-0.5 pl-1.5 pr-2 text-xs/5 font-semibold whitespace-nowrap text-kind-default ring ring-inset transition-colors hover:bg-kind-bg focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-kind-default",
			"add": "task-chip-add inline-flex cursor-pointer items-center gap-1 rounded-md border border-dashed border-kind-light bg-base-bg/60 py-px pl-1.5 pr-2 text-xs/5 font-medium whitespace-nowrap text-kind-default opacity-75 transition-all hover:border-solid hover:bg-kind-bg hover:opacity-100 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-kind-default",
			"drawer": "flex flex-col gap-3 border-t border-base-light/40 bg-base-bg px-4 py-3.5 max-sm:rounded-b-md sm:px-6 sm:py-4"
		},
		"meta": {
			"list": "task-meta-list basis-full flex flex-row flex-wrap items-center gap-x-4 gap-y-1 border-t border-base-light/40 pt-2.5 mt-1 text-sm text-base-medium",
			"item": "lp-badge task-meta-item inline-flex min-w-0 max-w-full items-center gap-1.5 rounded-xs py-0.5 text-sm leading-5 font-medium text-base-default transition-colors hover:text-kind-dark focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-kind-default"
		},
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
			"skipped": "text-sm italic text-delete-default",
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
		"tabAction": "tab-subtoggle group/toggle inline-flex h-7 shrink-0 items-center justify-center gap-1 rounded-md px-1 text-sm font-medium text-kind-default transition-colors duration-100 hover:bg-base-bg hover:text-kind-dark focus-visible:bg-surface-raised focus-visible:outline-2 focus-visible:outline-kind-default sm:px-1.5 sm:pr-2 cursor-pointer",
		"plain": "group/toggle action-icon-button transition-colors duration-100 hover:bg-surface-raised",
		"icon": {
			"documentSettings": "page-document-settings-icon",
			"active": "invisible group-data-[active=false]/toggle:group-hover/toggle:visible group-data-[active=true]/toggle:group-[:not(:hover)]/toggle:visible",
			"inactive": "invisible group-data-[active=true]/toggle:group-hover/toggle:visible group-data-[active=false]/toggle:group-[:not(:hover)]/toggle:visible",
			"enabled": "text-kind-default invisible group-data-[active=true]/toggle:visible",
			"disabled": "text-kind-default invisible group-data-[active=false]/toggle:visible"
		}
	},
	"upload": {
		"options": "outline rounded-md px-4 pb-4 flex flex-col gap-4 bg-surface outline-base-light",
		"processing": "pt-4 border-t border-base-light/50 flex flex-col gap-2 bg-surface",
		"contextRow": "flex flex-col sm:flex-row gap-3",
		"header": "text-lg font-bold pt-2 pb-1 text-kind-default",
		"dropzone": "relative flex min-h-24 w-full cursor-pointer select-none flex-col items-center justify-center gap-2 rounded-md border-2 border-dashed border-base-light bg-surface p-3 text-center text-sm text-base-medium italic transition-colors hover:border-kind-default hover:bg-kind-bg",
		"chip": "not-italic inline-flex cursor-pointer items-center gap-1 rounded-md border border-base-light/60 bg-surface/90 px-2.5 py-1 text-xs font-semibold text-base-default shadow-xs backdrop-blur-xs transition-colors hover:border-kind-default hover:bg-kind-bg hover:text-kind-dark focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-kind-default",
		"image": {
			"container": "relative aspect-square cursor-pointer select-none rounded-lg p-4 outline-2 outline-base-light outline-dashed transition-colors hover:outline-kind-default hover:bg-kind-bg",
			"text": "absolute top-0 right-0 w-full h-full flex flex-col items-center justify-center",
			"icon": "text-4xl mb-4 text-kind-default text-center"
		}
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
		},
		"photo": {
			"chip": "inline-flex cursor-pointer items-center gap-1.5 rounded-md border border-base-light/70 bg-surface px-2.5 py-1.5 text-sm font-semibold text-base-dark shadow-xs transition-colors hover:border-kind-default hover:bg-kind-bg hover:text-kind-dark focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-kind-default disabled:pointer-events-none disabled:opacity-50"
		}
	},
	"category": {
		"defaultForm": {
			"editor": "mt-4 flex w-full max-w-md flex-col gap-2"
		}
	},
	"filterBar": {
		"container": "mt-4 border-y border-base-light/50 bg-kind-bg px-4 py-3 sm:rounded-md sm:border sm:border-base-light/40 sm:px-4 sm:py-3.5",
		"inCard": "border-y border-base-light/50 bg-kind-bg px-4 py-3 sm:px-6 sm:py-3.5",
		"row": "flex flex-col gap-2",
		"chipsGroup": "flex min-w-0 flex-row flex-wrap items-center gap-2",
		"chips": "contents",
		"savedButton": "lp-filter-control inline-flex min-h-8 cursor-pointer items-center gap-1.5 rounded-md border border-base-light/80 bg-surface px-2.5 py-1 text-sm font-medium text-base-dark transition-colors hover:border-base-medium hover:bg-base-bg focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-kind-default max-sm:min-h-9",
		"addButton": "lp-filter-control inline-flex min-h-8 cursor-pointer items-center gap-1 rounded-md border border-dashed border-base-medium/70 bg-surface px-2.5 py-1 text-sm font-medium text-base-medium transition-colors hover:border-kind-default hover:bg-kind-bg hover:text-kind-dark focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-kind-default max-sm:min-h-9",
		"icon": "icon-sm text-base-medium",
		"chevron": "icon-xs text-base-medium",
		"actions": "flex w-fit max-w-full flex-row flex-wrap items-center gap-3 rounded-md bg-surface/80 px-3 py-1.5",
		"status": "lp-filter-control text-xs font-medium text-base-medium",
		"saveButton": "lp-filter-control inline-flex min-h-7 cursor-pointer items-center gap-1 rounded-md border border-kind-light bg-surface px-2.5 py-1 text-xs font-semibold text-kind-dark transition-colors hover:bg-kind-bg disabled:pointer-events-none disabled:opacity-50",
		"clearButton": "lp-filter-control inline-flex min-h-7 cursor-pointer items-center rounded-md px-2 py-1 text-xs font-medium text-base-medium transition-colors hover:bg-surface-raised hover:text-base-dark disabled:pointer-events-none disabled:opacity-50",
		"savedPopover": "lp-filter-popover w-[26rem] max-w-[calc(100vw-2rem)] flex-col divide-y divide-base-light/30 rounded-md bg-surface p-1.5 shadow-lg outline outline-base-light/60",
		"addPopover": "lp-filter-popover w-88 max-w-[calc(100vw-2rem)] flex-col gap-2.5 rounded-md bg-surface p-3 shadow-lg outline outline-base-light/60",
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
		"savedDelete": "group/toggle action-icon-button size-7 shrink-0 cursor-pointer transition-colors duration-100 hover:bg-surface-raised",
		"seg": "lp-filter-seg",
		"segOption": "lp-filter-seg-option",
		"srInput": "lp-filter-sr-input"
	},
	"permissions": {
		"root": "lp-permissions flex flex-col rounded-lg border border-base-light/50 bg-surface px-4 py-1 shadow-2xs sm:px-5",
		"section": {
			"global": "flex w-full flex-col gap-2 py-3.5 sm:flex-row sm:items-center sm:gap-4",
			"scoped": "flex w-full flex-col gap-2.5 py-3.5"
		},
		"heading": "flex items-center gap-2 text-sm font-semibold text-base-dark",
		"dot": "inline-block size-2 shrink-0 rounded-full bg-kind-default",
		"seg": "lp-permissions-seg",
		"segOption": "lp-permissions-seg-option",
		"srInput": "lp-permissions-sr-input",
		"row": "flex flex-row flex-wrap items-center gap-x-3 gap-y-2 rounded-md border border-base-light/40 bg-base-bg/50 px-2.5 py-2 sm:px-3",
		"remove": "order-2 ml-auto inline-flex size-8 shrink-0 cursor-pointer items-center justify-center rounded-md text-base-medium transition-colors hover:bg-delete-bg hover:text-delete-default focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-delete-default sm:order-3",
		"chip": {
			"active": "lp-badge ring-kind-light inline-flex min-w-0 max-w-full items-center gap-1 overflow-hidden rounded-md bg-surface py-0.5 pl-1.5 pr-2 text-xs/5 font-medium whitespace-nowrap text-kind-default ring ring-inset",
			"muted": "lp-badge inline-flex min-w-0 max-w-full items-center gap-1 overflow-hidden rounded-md bg-surface py-0.5 pl-1.5 pr-2 text-xs/5 font-medium whitespace-nowrap text-base-medium ring ring-inset ring-base-light/70"
		}
	}
}
