import { BaseUpload } from "../elements/base/baseUpload.ts";
import { buttons } from "../elements/buttons.ts";
import { UploadMenu, uploadElement } from "../elements/upload.ts";

const FILE_DROPZONE_TEXT =
	"Drop file(s) here, click to upload, or tap to choose camera/files";

export class FileUpload extends BaseUpload {
	declare messages: Record<string, string>;
	declare dropzone: ReturnType<typeof uploadElement.dropzone>;
	declare processing: ReturnType<typeof uploadElement.processing>;
	declare menuOptions: ("remove" | "replace" | "paste")[];
	declare submitButton: HTMLButtonElement;
	declare _created?: boolean;

	constructor(attributes: ConstructorParameters<typeof BaseUpload>[0]) {
		super(attributes);
		this.messages = {
			submit: "Upload Files",
			submitting: "Uploading Files",
			submitted: "Files Uploaded",
		};
		this.inputName = "file-upload";
		this.multiple = true;
		this.dropzone = uploadElement.dropzone({ text: FILE_DROPZONE_TEXT });
		this.processing = uploadElement.processing({
			aiCreate: this.target.dataset.aiCreate === "true",
		});
		this.uploadType = "file";
		this.menuOptions = ["remove", "replace", "paste"];
		this.uploadMenu = new UploadMenu(this);
		this.submitButton = buttons.submit({
			kind: "file",
			data: {
				visible: "false",
			},
		});
	}

	get html() {
		return [this.dropzone.element, this.processing.element];
	}

	_syncUploadMessages(fileCount: number) {
		if (fileCount === 1) {
			this.messages.submit = "Upload File";
			this.messages.submitting = "Uploading File";
			this.messages.submitted = "File Uploaded";
		} else if (fileCount > 1) {
			this.messages.submit = `Upload ${fileCount} Files`;
			this.messages.submitting = `Uploading ${fileCount} Files`;
			this.messages.submitted = `${fileCount} Files Uploaded`;
		} else {
			this.messages.submit = "Upload Files";
			this.messages.submitting = "Uploading Files";
			this.messages.submitted = "Files Uploaded";
		}
	}

	onFileAttached(
		...[_file, context]: Parameters<BaseUpload["onFileAttached"]>
	) {
		const fileCount = this.fileInput?.element.files?.length || 0;
		this._syncUploadMessages(fileCount);
		this.form?.resetSubmitButton();
		this.processing.prefill({
			filename: context.filename,
			isTextFile: context.isTextFile,
			fileCount,
		});
	}

	reset() {
		super.reset();
		this._syncUploadMessages(0);
		this.processing.clear();
	}

	created() {
		this._created = true;
	}

	postreconcile() {
		if (this._created) {
			this._created = false;
			this.reset();
		}
	}
}
