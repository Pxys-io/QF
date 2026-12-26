
// JSON Form Builder
class JsonFormBuilder {
    constructor() {
        this.fields = [];
        this.selectedField = null;
        this.fieldCounter = 0;
        this.targetFieldName = null;
        
        this.init();
    }
    
    init() {
        this.setupDragAndDrop();
        this.setupEventListeners();
    }
    
    setupDragAndDrop() {
        const palette = document.querySelector('.field-palette');
        const builderArea = document.getElementById('json-form-builder');
        
        if (!palette || !builderArea) return;
        
        // Drag start from palette
        palette.addEventListener('dragstart', (e) => {
            if (e.target.classList.contains('field-item')) {
                e.dataTransfer.setData('text/plain', e.target.dataset.fieldType);
                e.dataTransfer.effectAllowed = 'copy';
            }
        });
        
        // Drop zone events
        builderArea.addEventListener('dragover', (e) => {
            e.preventDefault();
            e.dataTransfer.dropEffect = 'copy';
            builderArea.classList.add('drag-over');
        });
        
        builderArea.addEventListener('dragleave', (e) => {
            if (!builderArea.contains(e.relatedTarget)) {
                builderArea.classList.remove('drag-over');
            }
        });
        
        builderArea.addEventListener('drop', (e) => {
            e.preventDefault();
            builderArea.classList.remove('drag-over');
            
            const fieldType = e.dataTransfer.getData('text/plain');
            if (fieldType) {
                this.addField(fieldType);
            }
        });
    }
    
    setupEventListeners() {
        // Click to select field
        document.getElementById('json-form-builder').addEventListener('click', (e) => {
            const fieldItem = e.target.closest('.form-field-item');
            if (fieldItem) {
                this.selectField(parseInt(fieldItem.dataset.fieldId));
            }
        });
    }
    
    addField(fieldType) {
        const fieldId = ++this.fieldCounter;
        const fieldData = {
            id: fieldId,
            type: fieldType,
            name: `field_${fieldId}`,
            label: this.getDefaultLabel(fieldType),
            required: false,
            placeholder: '',
            help_text: '',
            options: this.needsOptions(fieldType) ? ['Option 1', 'Option 2'] : [],
            validation: {},
            default_value: '',
            file_types: fieldType.includes('file') || fieldType.includes('image') || fieldType.includes('video') ? [] : undefined,
            max_file_size: fieldType.includes('file') || fieldType.includes('image') || fieldType.includes('video') ? 10 : undefined,
            allow_multiple: false
        };
        
        this.fields.push(fieldData);
        this.renderBuilder();
        this.selectField(fieldId);
    }
    
    needsOptions(fieldType) {
        return ['dropdown', 'radio', 'list_values'].includes(fieldType);
    }
    
    getDefaultLabel(fieldType) {
        const labels = {
            text: 'Text Field',
            email: 'Email Field',
            number: 'Number Field',
            date: 'Date Field',
            datetime: 'Date & Time Field',
            textarea: 'Text Area',
            checkbox: 'Checkbox',
            radio: 'Radio Button',
            dropdown: 'Dropdown',
            file: 'File Upload',
            image: 'Image Upload',
            video: 'Video Upload',
            list_values: 'List of Values'
        };
        return labels[fieldType] || 'Field';
    }
    
    renderBuilder() {
        const builderArea = document.getElementById('json-form-builder');
        
        if (this.fields.length === 0) {
            builderArea.innerHTML = `
                <div class="drop-zone">
                    <p class="text-muted text-center mb-0">
                        <i class="fas fa-plus-circle"></i><br>
                        Drag fields here to build your form
                    </p>
                </div>
            `;
            return;
        }
        
        let html = '';
        this.fields.forEach(field => {
            html += this.renderField(field);
        });
        
        builderArea.innerHTML = html;
    }
    
    renderField(field) {
        let fieldHtml = '';
        
        switch (field.type) {
            case 'text':
            case 'email':
                fieldHtml = `<input type="${field.type}" class="form-control" placeholder="${field.placeholder}" disabled>`;
                break;
            case 'number':
                fieldHtml = `<input type="number" class="form-control" placeholder="${field.placeholder}" disabled>`;
                break;
            case 'date':
                fieldHtml = `<input type="date" class="form-control" disabled>`;
                break;
            case 'datetime':
                fieldHtml = `<input type="datetime-local" class="form-control" disabled>`;
                break;
            case 'textarea':
                fieldHtml = `<textarea class="form-control" placeholder="${field.placeholder}" disabled></textarea>`;
                break;
            case 'checkbox':
                fieldHtml = `
                    <div class="form-check">
                        <input type="checkbox" class="form-check-input" disabled>
                        <label class="form-check-label">${field.label}</label>
                    </div>
                `;
                break;
            case 'radio':
                fieldHtml = field.options.map((option, index) => `
                    <div class="form-check">
                        <input type="radio" class="form-check-input" name="${field.name}" disabled>
                        <label class="form-check-label">${option}</label>
                    </div>
                `).join('');
                break;
            case 'dropdown':
                fieldHtml = `
                    <select class="form-select" disabled>
                        <option>Choose...</option>
                        ${field.options.map(option => `<option>${option}</option>`).join('')}
                    </select>
                `;
                break;
            case 'list_values':
                fieldHtml = `
                    <select class="form-select" ${field.allow_multiple ? 'multiple' : ''} disabled>
                        ${field.options.map(option => `<option>${option}</option>`).join('')}
                    </select>
                `;
                break;
            case 'file':
            case 'image':
            case 'video':
                fieldHtml = `<input type="file" class="form-control" disabled>`;
                break;
        }
        
        return `
            <div class="form-field-item ${this.selectedField == field.id ? 'selected' : ''}" 
                 data-field-id="${field.id}">
                <div class="field-controls">
                    <button type="button" class="btn btn-sm btn-outline-primary" onclick="jsonBuilder.moveFieldUp(${field.id})">
                        <i class="fas fa-arrow-up"></i>
                    </button>
                    <button type="button" class="btn btn-sm btn-outline-primary" onclick="jsonBuilder.moveFieldDown(${field.id})">
                        <i class="fas fa-arrow-down"></i>
                    </button>
                    <button type="button" class="btn btn-sm btn-outline-danger" onclick="jsonBuilder.removeField(${field.id})">
                        <i class="fas fa-trash"></i>
                    </button>
                </div>
                <label class="form-label">
                    ${field.label}${field.required ? ' <span class="text-danger">*</span>' : ''}
                </label>
                ${fieldHtml}
                ${field.help_text ? `<small class="form-text text-muted">${field.help_text}</small>` : ''}
            </div>
        `;
    }
    
    selectField(fieldId) {
        this.selectedField = fieldId;
        this.renderBuilder();
        this.renderProperties();
    }
    
    renderProperties() {
        const propertiesPanel = document.getElementById('field-properties');
        
        if (!this.selectedField) {
            propertiesPanel.innerHTML = '<p class="text-muted">Select a field to edit its properties</p>';
            return;
        }
        
        const field = this.fields.find(f => f.id === this.selectedField);
        if (!field) return;
        
        let html = `
            <div class="form-group">
                <label class="form-label">Field Name</label>
                <input type="text" class="form-control form-control-sm" value="${field.name}" 
                       onchange="jsonBuilder.updateField('name', this.value)">
            </div>
            
            <div class="form-group">
                <label class="form-label">Label</label>
                <input type="text" class="form-control form-control-sm" value="${field.label}" 
                       onchange="jsonBuilder.updateField('label', this.value)">
            </div>
            
            <div class="form-group">
                <div class="form-check">
                    <input type="checkbox" class="form-check-input" ${field.required ? 'checked' : ''} 
                           onchange="jsonBuilder.updateField('required', this.checked)">
                    <label class="form-check-label">Required</label>
                </div>
            </div>
        `;
        
        if (['text', 'textarea', 'email', 'number'].includes(field.type)) {
            html += `
                <div class="form-group">
                    <label class="form-label">Placeholder</label>
                    <input type="text" class="form-control form-control-sm" value="${field.placeholder}" 
                           onchange="jsonBuilder.updateField('placeholder', this.value)">
                </div>
            `;
        }
        
        html += `
            <div class="form-group">
                <label class="form-label">Help Text</label>
                <textarea class="form-control form-control-sm" rows="2" 
                          onchange="jsonBuilder.updateField('help_text', this.value)">${field.help_text}</textarea>
            </div>
        `;
        
        if (['dropdown', 'radio', 'list_values'].includes(field.type)) {
            html += `
                <div class="form-group">
                    <label class="form-label">Options</label>
                    <div class="options-list">
                        ${field.options.map((option, index) => `
                            <div class="option-item">
                                <input type="text" class="form-control form-control-sm" value="${option}" 
                                       onchange="jsonBuilder.updateOption(${index}, this.value)">
                                <button type="button" class="btn btn-sm btn-outline-danger" 
                                        onclick="jsonBuilder.removeOption(${index})">
                                    <i class="fas fa-times"></i>
                                </button>
                            </div>
                        `).join('')}
                    </div>
                    <button type="button" class="btn btn-sm btn-outline-primary mt-2" 
                            onclick="jsonBuilder.addOption()">
                        <i class="fas fa-plus"></i> Add Option
                    </button>
                </div>
            `;
        }
        
        if (field.type === 'list_values') {
            html += `
                <div class="form-group">
                    <div class="form-check">
                        <input type="checkbox" class="form-check-input" ${field.allow_multiple ? 'checked' : ''} 
                               onchange="jsonBuilder.updateField('allow_multiple', this.checked)">
                        <label class="form-check-label">Allow Multiple</label>
                    </div>
                </div>
            `;
        }
        
        if (['file', 'image', 'video'].includes(field.type)) {
            html += `
                <div class="form-group">
                    <label class="form-label">File Types</label>
                    <input type="text" class="form-control form-control-sm" 
                           value="${field.file_types ? field.file_types.join(',') : ''}" 
                           placeholder=".jpg,.png,.pdf"
                           onchange="jsonBuilder.updateField('file_types', this.value.split(','))">
                </div>
                
                <div class="form-group">
                    <label class="form-label">Max File Size (MB)</label>
                    <input type="number" class="form-control form-control-sm" 
                           value="${field.max_file_size || 10}" 
                           onchange="jsonBuilder.updateField('max_file_size', parseInt(this.value))">
                </div>
            `;
        }
        
        if (['text', 'textarea'].includes(field.type)) {
            html += `
                <div class="form-group">
                    <label class="form-label">Min Length</label>
                    <input type="number" class="form-control form-control-sm" 
                           value="${field.validation.minLength || ''}" 
                           onchange="jsonBuilder.updateValidation('minLength', this.value)">
                </div>
                
                <div class="form-group">
                    <label class="form-label">Max Length</label>
                    <input type="number" class="form-control form-control-sm" 
                           value="${field.validation.maxLength || ''}" 
                           onchange="jsonBuilder.updateValidation('maxLength', this.value)">
                </div>
            `;
        }
        
        if (field.type === 'number') {
            html += `
                <div class="form-group">
                    <label class="form-label">Min Value</label>
                    <input type="number" class="form-control form-control-sm" 
                           value="${field.validation.min || ''}" 
                           onchange="jsonBuilder.updateValidation('min', this.value)">
                </div>
                
                <div class="form-group">
                    <label class="form-label">Max Value</label>
                    <input type="number" class="form-control form-control-sm" 
                           value="${field.validation.max || ''}" 
                           onchange="jsonBuilder.updateValidation('max', this.value)">
                </div>
            `;
        }
        
        html += `
            <div class="form-group">
                <label class="form-label">Default Value</label>
                <input type="text" class="form-control form-control-sm" value="${field.default_value}" 
                       onchange="jsonBuilder.updateField('default_value', this.value)">
            </div>
        `;
        
        propertiesPanel.innerHTML = html;
    }
    
    updateField(property, value) {
        const field = this.fields.find(f => f.id === this.selectedField);
        if (field) {
            field[property] = value;
            this.renderBuilder();
        }
    }
    
    updateValidation(property, value) {
        const field = this.fields.find(f => f.id === this.selectedField);
        if (field) {
            if (!field.validation) field.validation = {};
            field.validation[property] = value;
        }
    }
    
    updateOption(index, value) {
        const field = this.fields.find(f => f.id === this.selectedField);
        if (field && field.options) {
            field.options[index] = value;
        }
    }
    
    addOption() {
        const field = this.fields.find(f => f.id === this.selectedField);
        if (field && field.options) {
            field.options.push('New Option');
            this.renderProperties();
        }
    }
    
    removeOption(index) {
        const field = this.fields.find(f => f.id === this.selectedField);
        if (field && field.options) {
            field.options.splice(index, 1);
            this.renderProperties();
        }
    }
    
    moveFieldUp(fieldId) {
        const index = this.fields.findIndex(f => f.id === fieldId);
        if (index > 0) {
            [this.fields[index], this.fields[index - 1]] = [this.fields[index - 1], this.fields[index]];
            this.renderBuilder();
        }
    }
    
    moveFieldDown(fieldId) {
        const index = this.fields.findIndex(f => f.id === fieldId);
        if (index < this.fields.length - 1) {
            [this.fields[index], this.fields[index + 1]] = [this.fields[index + 1], this.fields[index]];
            this.renderBuilder();
        }
    }
    
    removeField(fieldId) {
        this.fields = this.fields.filter(f => f.id !== fieldId);
        if (this.selectedField === fieldId) {
            this.selectedField = null;
        }
        this.renderBuilder();
        this.renderProperties();
    }
    
    loadForm(jsonData) {
        try {
            if (typeof jsonData === 'string') {
                jsonData = JSON.parse(jsonData);
            }
            
            this.fields = jsonData.map((field, index) => ({
                id: ++this.fieldCounter,
                ...field
            }));
            
            this.renderBuilder();
            this.selectedField = null;
            this.renderProperties();
        } catch (e) {
            console.error('Error loading form:', e);
        }
    }
    
    exportForm() {
        return this.fields.map(field => {
            const exported = {
                type: field.type,
                name: field.name,
                label: field.label,
                required: field.required
            };
            
            if (field.placeholder) exported.placeholder = field.placeholder;
            if (field.help_text) exported.help_text = field.help_text;
            if (field.options && field.options.length) exported.options = field.options;
            if (field.validation && Object.keys(field.validation).length) exported.validation = field.validation;
            if (field.default_value) exported.default_value = field.default_value;
            if (field.allow_multiple) exported.allow_multiple = field.allow_multiple;
            if (field.file_types && field.file_types.length) exported.file_types = field.file_types;
            if (field.max_file_size) exported.max_file_size = field.max_file_size;
            
            return exported;
        });
    }
    
    clear() {
        this.fields = [];
        this.selectedField = null;
        this.fieldCounter = 0;
        this.renderBuilder();
        this.renderProperties();
    }
    
    preview() {
        const previewModal = new bootstrap.Modal(document.getElementById('jsonFormPreviewModal'));
        const previewContainer = document.getElementById('json-form-preview');
        
        let html = '<form>';
        
        this.fields.forEach(field => {
            html += '<div class="mb-3">';
            html += `<label class="form-label">${field.label}${field.required ? ' <span class="text-danger">*</span>' : ''}</label>`;
            
            switch (field.type) {
                case 'text':
                case 'email':
                case 'number':
                case 'date':
                case 'datetime':
                    html += `<input type="${field.type}" class="form-control" placeholder="${field.placeholder}" ${field.required ? 'required' : ''}>`;
                    break;
                case 'textarea':
                    html += `<textarea class="form-control" placeholder="${field.placeholder}" ${field.required ? 'required' : ''}></textarea>`;
                    break;
                case 'checkbox':
                    html += `
                        <div class="form-check">
                            <input type="checkbox" class="form-check-input" ${field.required ? 'required' : ''}>
                            <label class="form-check-label">${field.label}</label>
                        </div>
                    `;
                    break;
                case 'radio':
                    if (field.options) {
                        field.options.forEach((option, index) => {
                            html += `
                                <div class="form-check">
                                    <input type="radio" class="form-check-input" name="${field.name}" value="${option}" ${field.required ? 'required' : ''}>
                                    <label class="form-check-label">${option}</label>
                                </div>
                            `;
                        });
                    }
                    break;
                case 'dropdown':
                    html += `<select class="form-select" ${field.required ? 'required' : ''}>`;
                    html += '<option value="">Choose...</option>';
                    if (field.options) {
                        field.options.forEach(option => {
                            html += `<option value="${option}">${option}</option>`;
                        });
                    }
                    html += '</select>';
                    break;
                case 'list_values':
                    html += `<select class="form-select" ${field.allow_multiple ? 'multiple' : ''} ${field.required ? 'required' : ''}>`;
                    if (field.options) {
                        field.options.forEach(option => {
                            html += `<option value="${option}">${option}</option>`;
                        });
                    }
                    html += '</select>';
                    break;
                case 'file':
                case 'image':
                case 'video':
                    html += `<input type="file" class="form-control" ${field.required ? 'required' : ''}>`;
                    break;
            }
            
            if (field.help_text) {
                html += `<small class="form-text text-muted">${field.help_text}</small>`;
            }
            
            html += '</div>';
        });
        
        html += '<button type="button" class="btn btn-primary">Submit</button>';
        html += '</form>';
        
        previewContainer.innerHTML = html;
        previewModal.show();
    }
}

// Global instance
let jsonBuilder;

// Global functions for modal interactions
function openJsonBuilder(fieldName, existingData = null) {
    if (!jsonBuilder) {
        jsonBuilder = new JsonFormBuilder();
    }
    
    jsonBuilder.targetFieldName = fieldName;
    
    if (existingData && existingData.trim()) {
        try {
            jsonBuilder.loadForm(existingData);
        } catch (e) {
            console.error('Error loading existing data:', e);
            jsonBuilder.clear();
        }
    } else {
        jsonBuilder.clear();
    }
    
    const modal = new bootstrap.Modal(document.getElementById('jsonBuilderModal'));
    modal.show();
}

function saveJsonForm() {
    if (!jsonBuilder || !jsonBuilder.targetFieldName) {
        console.error('JSON Builder not initialized or target field not set');
        return;
    }
    
    try {
        const formData = jsonBuilder.exportForm();
        console.log('Exporting form data:', formData);
        
        const jsonString = JSON.stringify(formData, null, 2);
        console.log('JSON string to save:', jsonString);
        
        const targetField = document.getElementById(jsonBuilder.targetFieldName);
        if (targetField) {
            targetField.value = jsonString;
            console.log('Updated hidden field:', targetField.value);
        }
        
        // Also update any visible textarea for the user to see
        const visibleTextarea = document.querySelector(`textarea[name="${jsonBuilder.targetFieldName}"]`);
        if (visibleTextarea) {
            visibleTextarea.value = jsonString;
            console.log('Updated visible textarea:', visibleTextarea.value);
        }
        
        // Trigger change event to ensure form validation
        if (targetField) {
            targetField.dispatchEvent(new Event('change'));
            targetField.dispatchEvent(new Event('input'));
        }
        if (visibleTextarea) {
            visibleTextarea.dispatchEvent(new Event('change'));
            visibleTextarea.dispatchEvent(new Event('input'));
        }
        
        // Show success message
        const alert = document.createElement('div');
        alert.className = 'alert alert-success alert-dismissible fade show';
        alert.innerHTML = `
            <i class="fas fa-check me-2"></i>JSON form configuration saved successfully!
            <button type="button" class="btn-close" data-bs-dismiss="alert"></button>
        `;
        document.querySelector('.modal-body').prepend(alert);
        
        // Auto-hide the alert after 2 seconds
        setTimeout(() => {
            if (alert && alert.parentNode) {
                alert.remove();
            }
        }, 2000);
        
    } catch (error) {
        console.error('Error saving JSON form:', error);
        alert('Error saving JSON form: ' + error.message);
        return;
    }
    
    bootstrap.Modal.getInstance(document.getElementById('jsonBuilderModal')).hide();
}

function previewJsonForm() {
    if (jsonBuilder) {
        jsonBuilder.preview();
    }
}

function clearJsonForm() {
    if (jsonBuilder && confirm('Are you sure you want to clear the form?')) {
        jsonBuilder.clear();
    }
}
