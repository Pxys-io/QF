/**
 * Enhanced File Upload functionality with drag & drop support
 */

class FileUploadHandler {
    constructor(fieldName) {
        this.fieldName = fieldName;
        this.uploadedFiles = [];
        this.maxFileSize = 50 * 1024 * 1024; // 50MB default
        this.allowedTypes = [];
        this.allowMultiple = false;
        
        this.initializeField();
    }
    
    initializeField() {
        const container = document.getElementById(`upload-${this.fieldName}`);
        if (!container) return;
        
        const fileInput = document.getElementById(this.fieldName);
        if (!fileInput) return;
        
        // Get field configuration
        this.allowMultiple = fileInput.hasAttribute('multiple');
        
        // Get max file size from field config (if available)
        const maxSizeText = Array.from(container.querySelectorAll('.form-text')).find(el => el.textContent.includes('Max size'));
        if (maxSizeText) {
            const match = maxSizeText.textContent.match(/(\d+)MB/);
            if (match) {
                this.maxFileSize = parseInt(match[1]) * 1024 * 1024;
            }
        }
        
        // Get allowed types
        const accept = fileInput.getAttribute('accept');
        if (accept) {
            this.allowedTypes = accept.split(',').map(type => type.trim());
        }
    }
    
    validateFile(file) {
        const errors = [];
        
        // Check file size
        if (file.size > this.maxFileSize) {
            errors.push(`File "${file.name}" is too large. Maximum size is ${this.maxFileSize / (1024 * 1024)}MB.`);
        }
        
        // Check file type
        if (this.allowedTypes.length > 0) {
            const fileExt = '.' + file.name.split('.').pop().toLowerCase();
            const mimeType = file.type.toLowerCase();
            
            const isAllowed = this.allowedTypes.some(type => {
                if (type.startsWith('.')) {
                    return type.toLowerCase() === fileExt;
                } else {
                    return mimeType.startsWith(type.toLowerCase());
                }
            });
            
            if (!isAllowed) {
                errors.push(`File type "${fileExt}" is not allowed for "${file.name}".`);
            }
        }
        
        return errors;
    }
    
    async uploadFile(file) {
        const formData = new FormData();
        formData.append('file', file);
        const fieldId = this.getFieldId();
        if (fieldId) {
            formData.append('field_id', fieldId);
        }
        
        try {
            const response = await fetch('/forms/upload', {
                method: 'POST',
                body: formData,
                headers: {
                    'X-CSRFToken': this.getCSRFToken()
                }
            });
            
            const result = await response.json();
            
            if (result.success) {
                return result;
            } else {
                throw new Error(result.error || 'Upload failed');
            }
        } catch (error) {
            console.error('Upload error:', error);
            throw error;
        }
    }
    
    getFieldId() {
        // Try to get field ID from data attribute or form context
        const container = document.getElementById(`upload-${this.fieldName}`);
        return container ? container.dataset.fieldId : null;
    }
    
    getCSRFToken() {
        const token = document.querySelector('meta[name=csrf-token]');
        return token ? token.getAttribute('content') : '';
    }
    
    async handleFiles(files) {
        const fileArray = Array.from(files);
        
        // Validate files
        const validFiles = [];
        const errors = [];
        
        for (const file of fileArray) {
            const fileErrors = this.validateFile(file);
            if (fileErrors.length === 0) {
                validFiles.push(file);
            } else {
                errors.push(...fileErrors);
            }
        }
        
        // Show validation errors
        if (errors.length > 0) {
            this.showErrors(errors);
        }
        
        // Upload valid files
        if (validFiles.length > 0) {
            await this.uploadFiles(validFiles);
        }
    }
    
    async uploadFiles(files) {
        const container = document.getElementById(`upload-${this.fieldName}`);
        const filesContainer = document.getElementById(`files-${this.fieldName}`);
        const fileList = filesContainer.querySelector('.file-list');
        
        for (const file of files) {
            // Create progress indicator
            const progressItem = this.createProgressItem(file);
            fileList.appendChild(progressItem);
            filesContainer.style.display = 'block';
            
            try {
                const result = await this.uploadFile(file);
                
                // Update progress item with success
                this.updateProgressItem(progressItem, result, 'success');
                
                // Add to uploaded files list
                this.uploadedFiles.push(result);
                
                // Update hidden field
                this.updateHiddenField();
                
            } catch (error) {
                // Update progress item with error
                this.updateProgressItem(progressItem, { error: error.message }, 'error');
            }
        }
    }
    
    createProgressItem(file) {
        const item = document.createElement('div');
        item.className = 'file-progress-item border rounded p-2 mb-2';
        item.innerHTML = `
            <div class="d-flex align-items-center">
                <div class="file-icon me-2">
                    <i class="fas fa-file"></i>
                </div>
                <div class="file-info flex-grow-1">
                    <div class="file-name">${file.name}</div>
                    <div class="file-size text-muted small">${this.formatFileSize(file.size)}</div>
                </div>
                <div class="file-status">
                    <div class="spinner-border spinner-border-sm" role="status">
                        <span class="visually-hidden">Uploading...</span>
                    </div>
                </div>
            </div>
        `;
        return item;
    }
    
    updateProgressItem(item, result, status) {
        const statusDiv = item.querySelector('.file-status');
        const fileIcon = item.querySelector('.file-icon i');
        
        if (status === 'success') {
            statusDiv.innerHTML = `
                <button type="button" class="btn btn-sm btn-outline-danger" onclick="removeUploadedFile('${this.fieldName}', ${result.file_id})">
                    <i class="fas fa-times"></i>
                </button>
            `;
            fileIcon.className = this.getFileIcon(result.file_category);
            item.classList.add('border-success');
            item.dataset.fileId = result.file_id;
        } else if (status === 'error') {
            statusDiv.innerHTML = `
                <span class="text-danger" title="${result.error}">
                    <i class="fas fa-exclamation-triangle"></i>
                </span>
            `;
            item.classList.add('border-danger');
        }
    }
    
    getFileIcon(category) {
        const icons = {
            'image': 'fas fa-image',
            'video': 'fas fa-video',
            'document': 'fas fa-file-alt',
            'spreadsheet': 'fas fa-file-excel',
            'presentation': 'fas fa-file-powerpoint',
            'archive': 'fas fa-file-archive',
            'audio': 'fas fa-file-audio'
        };
        return icons[category] || 'fas fa-file';
    }
    
    formatFileSize(bytes) {
        if (bytes === 0) return '0 Bytes';
        const k = 1024;
        const sizes = ['Bytes', 'KB', 'MB', 'GB'];
        const i = Math.floor(Math.log(bytes) / Math.log(k));
        return parseFloat((bytes / Math.pow(k, i)).toFixed(2)) + ' ' + sizes[i];
    }
    
    removeFile(fileId) {
        this.uploadedFiles = this.uploadedFiles.filter(file => file.file_id !== fileId);
        
        const item = document.querySelector(`[data-file-id="${fileId}"]`);
        if (item) {
            item.remove();
        }
        
        this.updateHiddenField();
        
        // Hide files container if no files
        if (this.uploadedFiles.length === 0) {
            const filesContainer = document.getElementById(`files-${this.fieldName}`);
            if (filesContainer) {
                filesContainer.style.display = 'none';
            }
        }
    }
    
    updateHiddenField() {
        const hiddenField = document.getElementById(`${this.fieldName}_data`);
        if (hiddenField) {
            hiddenField.value = JSON.stringify(this.uploadedFiles);
        }
    }
    
    showErrors(errors) {
        const container = document.getElementById(`upload-${this.fieldName}`);
        
        // Remove existing error alerts
        container.querySelectorAll('.alert-danger').forEach(alert => alert.remove());
        
        // Create error alert
        const alert = document.createElement('div');
        alert.className = 'alert alert-danger alert-dismissible fade show mt-2';
        alert.innerHTML = `
            <strong>Upload Errors:</strong>
            <ul class="mb-0 mt-1">
                ${errors.map(error => `<li>${error}</li>`).join('')}
            </ul>
            <button type="button" class="btn-close" data-bs-dismiss="alert"></button>
        `;
        
        container.appendChild(alert);
        
        // Auto-dismiss after 10 seconds
        setTimeout(() => {
            if (alert.parentNode) {
                alert.remove();
            }
        }, 10000);
    }
}

// Global file upload instances
const fileUploadInstances = {};

// Drag and drop handlers
function handleDragOver(e) {
    e.preventDefault();
    e.stopPropagation();
    e.currentTarget.classList.add('drag-over');
}

function handleDragLeave(e) {
    e.preventDefault();
    e.stopPropagation();
    e.currentTarget.classList.remove('drag-over');
}

function handleFileDrop(e, fieldName) {
    e.preventDefault();
    e.stopPropagation();
    e.currentTarget.classList.remove('drag-over');
    
    const files = e.dataTransfer.files;
    if (files.length > 0) {
        if (!fileUploadInstances[fieldName]) {
            fileUploadInstances[fieldName] = new FileUploadHandler(fieldName);
        }
        fileUploadInstances[fieldName].handleFiles(files);
    }
}

// File input change handler
function handleFileSelect(e, fieldName) {
    const files = e.target.files;
    if (files.length > 0) {
        if (!fileUploadInstances[fieldName]) {
            fileUploadInstances[fieldName] = new FileUploadHandler(fieldName);
        }
        fileUploadInstances[fieldName].handleFiles(files);
    }
}

// Remove uploaded file
function removeUploadedFile(fieldName, fileId) {
    if (fileUploadInstances[fieldName]) {
        fileUploadInstances[fieldName].removeFile(fileId);
    }
}

// Initialize file upload handlers on page load
document.addEventListener('DOMContentLoaded', function() {
    // Initialize file upload instances for existing file fields
    document.querySelectorAll('[id^="upload-"]').forEach(container => {
        const fieldName = container.id.replace('upload-', '');
        fileUploadInstances[fieldName] = new FileUploadHandler(fieldName);
    });
});

// CSS for file upload components
const fileUploadCSS = `
.file-drop-zone {
    transition: all 0.3s ease;
    min-height: 120px;
    display: flex;
    flex-direction: column;
    justify-content: center;
    align-items: center;
}

.file-drop-zone.drag-over {
    border-color: #0d6efd !important;
    background-color: #e7f3ff;
}

.file-progress-item {
    background-color: #f8f9fa;
}

.file-progress-item.border-success {
    background-color: #d1e7dd;
}

.file-progress-item.border-danger {
    background-color: #f8d7da;
}

.file-icon {
    width: 40px;
    text-align: center;
}

.file-icon i {
    font-size: 1.5rem;
}

.uploaded-files h6 {
    color: #495057;
    font-weight: 600;
}
`;

// Inject CSS
const fileUploadStyle = document.createElement('style');
fileUploadStyle.textContent = fileUploadCSS;
document.head.appendChild(fileUploadStyle);