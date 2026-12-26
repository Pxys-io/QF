
// Dynamic Forms JavaScript

// Get CSRF token from meta tag
function getCSRFToken() {
    const token = document.querySelector('meta[name=csrf-token]');
    return token ? token.getAttribute('content') : '';
}

// Initialize dynamic form functionality when page loads
document.addEventListener('DOMContentLoaded', function() {
    initializeDynamicDropdowns();
    initializeJsonSubforms();
    initializeConditionalLogic();
});

// Dynamic dropdown population
function initializeDynamicDropdowns() {
    const dynamicDropdowns = document.querySelectorAll('select[data-dynamic-source]');
    
    dynamicDropdowns.forEach(select => {
        const tableId = select.getAttribute('data-dynamic-source');
        const displayField = select.getAttribute('data-display-field');
        const valueField = select.getAttribute('data-value-field');
        
        if (tableId) {
            loadDropdownData(select, tableId, displayField, valueField);
        }
    });
}

function loadDropdownData(selectElement, tableId, displayField, valueField) {
    fetch(`/forms/api/table/${tableId}/data`, {
        headers: {
            'X-CSRFToken': getCSRFToken()
        }
    })
        .then(response => response.json())
        .then(data => {
            // Clear existing options except the first one
            const firstOption = selectElement.options[0];
            selectElement.innerHTML = '';
            selectElement.appendChild(firstOption);

            data.data.forEach(record => {
                const option = document.createElement('option');
                option.value = record[valueField] || record.id;

                // Build display text
                if (displayField && displayField.includes(',')) {
                    // Multiple fields combined
                    const fields = displayField.split(',');
                    const displayParts = fields.map(field => record[field.trim()] || '').filter(part => part);
                    option.textContent = displayParts.join(' - ');
                } else {
                    // Single field
                    option.textContent = record[displayField] || record.id;
                }

                selectElement.appendChild(option);
            });
        })
        .catch(error => {
            console.error('Error loading dropdown data:', error);
        });
}

// JSON sub-form handling
function initializeJsonSubforms() {
    const jsonSubforms = document.querySelectorAll('.json-subform');
    
    jsonSubforms.forEach(subform => {
        const hiddenInput = subform.parentElement.querySelector('input[type="hidden"]');
        if (hiddenInput) {
            // Collect data from sub-form fields and store in hidden input
            const fields = subform.querySelectorAll('input, textarea, select');
            fields.forEach(field => {
                field.addEventListener('change', function() {
                    updateJsonData(subform, hiddenInput);
                });
            });
        }
    });
}

function updateJsonData(subform, hiddenInput) {
    const data = {};
    const fields = subform.querySelectorAll('input, textarea, select');
    
    fields.forEach(field => {
        const fieldName = field.name.split('_').slice(-1)[0]; // Get the last part after underscore
        
        if (field.type === 'checkbox') {
            data[fieldName] = field.checked;
        } else if (field.type === 'number') {
            data[fieldName] = field.value ? parseFloat(field.value) : null;
        } else {
            data[fieldName] = field.value;
        }
    });
    
    hiddenInput.value = JSON.stringify(data);
}

// Conditional logic for field visibility
function initializeConditionalLogic() {
    // This will be implemented based on conditional_logic field configuration
    const fieldsWithConditions = document.querySelectorAll('[data-show-if-field]');
    
    fieldsWithConditions.forEach(field => {
        const dependentFieldName = field.getAttribute('data-show-if-field');
        const expectedValue = field.getAttribute('data-show-if-value');
        const dependentField = document.querySelector(`[name="${dependentFieldName}"]`);
        
        if (dependentField) {
            dependentField.addEventListener('change', function() {
                const shouldShow = this.value === expectedValue;
                field.style.display = shouldShow ? 'block' : 'none';
            });
            
            // Initial check
            const shouldShow = dependentField.value === expectedValue;
            field.style.display = shouldShow ? 'block' : 'none';
        }
    });
}

// Form validation
function validateForm(formElement) {
    let isValid = true;
    const errors = [];
    
    // Validate required fields
    const requiredFields = formElement.querySelectorAll('[required]');
    requiredFields.forEach(field => {
        if (!field.value.trim()) {
            isValid = false;
            errors.push(`${field.labels[0]?.textContent || field.name} is required`);
            field.classList.add('is-invalid');
        } else {
            field.classList.remove('is-invalid');
        }
    });
    
    // Validate JSON sub-forms
    const jsonSubforms = formElement.querySelectorAll('.json-subform');
    jsonSubforms.forEach(subform => {
        const hiddenInput = subform.parentElement.querySelector('input[type="hidden"]');
        if (hiddenInput) {
            updateJsonData(subform, hiddenInput);
        }
    });
    
    if (!isValid) {
        // Show errors
        const errorDiv = document.createElement('div');
        errorDiv.className = 'alert alert-danger';
        errorDiv.innerHTML = '<strong>Please fix the following errors:</strong><ul>' + 
            errors.map(error => `<li>${error}</li>`).join('') + '</ul>';
        
        formElement.insertBefore(errorDiv, formElement.firstChild);
        
        // Remove error after 5 seconds
        setTimeout(() => {
            errorDiv.remove();
        }, 5000);
    }
    
    return isValid;
}

// JSON Builder functionality (legacy support)
function openJsonBuilder(fieldName, schema = {}) {
    const modal = new bootstrap.Modal(document.getElementById('jsonBuilderModal'));
    const content = document.getElementById('json-builder-content');
    
    content.innerHTML = `
        <div class="mb-3">
            <label class="form-label">JSON Schema</label>
            <textarea class="form-control" id="json-schema-input" rows="10" placeholder="Enter JSON schema...">${JSON.stringify(schema, null, 2)}</textarea>
        </div>
        <div class="d-flex justify-content-end gap-2">
            <button type="button" class="btn btn-secondary" data-bs-dismiss="modal">Cancel</button>
            <button type="button" class="btn btn-primary" onclick="saveJsonSchema('${fieldName}')">Save Schema</button>
        </div>
    `;
    
    modal.show();
}

function saveJsonSchema(fieldName) {
    const schemaInput = document.getElementById('json-schema-input');
    const targetField = document.getElementById(fieldName);
    
    try {
        JSON.parse(schemaInput.value); // Validate JSON
        targetField.value = schemaInput.value;
        bootstrap.Modal.getInstance(document.getElementById('jsonBuilderModal')).hide();
    } catch (e) {
        alert('Invalid JSON format');
    }
}
function handleFieldTypeChange(select) {
    const fieldType = select.value;
    const container = select.closest('.form-container');
    
    // Hide all conditional fields
    container.querySelectorAll('.conditional-field').forEach(field => {
        field.style.display = 'none';
    });
    
    // Show relevant fields based on type
    switch (fieldType) {
        case 'text':
        case 'textarea':
        case 'email':
            container.querySelector('.text-options').style.display = 'block';
            break;
        case 'number':
            container.querySelector('.number-options').style.display = 'block';
            break;
        case 'file':
        case 'image':
        case 'video':
            container.querySelector('.file-options').style.display = 'block';
            break;
        case 'dropdown':
        case 'radio':
        case 'checkbox':
            container.querySelector('.choice-options').style.display = 'block';
            break;
        case 'json_subform':
            container.querySelector('.json-options').style.display = 'block';
            break;
    }
}

// Form preview functionality
function previewForm(formId) {
    fetch(`/forms/api/${formId}/preview`, {
        headers: {
            'X-CSRFToken': getCSRFToken()
        }
    })
        .then(response => response.json())
        .then(data => {
            const previewContainer = document.getElementById('form-preview');
            previewContainer.innerHTML = renderFormPreview(data);
        })
        .catch(error => {
            console.error('Error loading form preview:', error);
        });
}

function renderFormPreview(formData) {
    let html = `<div class="card">
        <div class="card-header">
            <h5>${formData.display_name}</h5>
            <p class="mb-0 text-muted">${formData.description || ''}</p>
        </div>
        <div class="card-body">`;
    
    formData.fields.forEach(field => {
        html += renderFieldPreview(field);
    });
    
    html += `<button type="button" class="btn btn-primary mt-3">Submit Form</button>
        </div>
    </div>`;
    
    return html;
}

function renderFieldPreview(field) {
    let html = `<div class="mb-3">
        <label class="form-label">${field.label}${field.required ? ' <span class="text-danger">*</span>' : ''}</label>`;
    
    switch (field.type) {
        case 'text':
        case 'email':
            html += `<input type="${field.type}" class="form-control" placeholder="${field.placeholder || ''}" disabled>`;
            break;
        case 'textarea':
            html += `<textarea class="form-control" placeholder="${field.placeholder || ''}" disabled></textarea>`;
            break;
        case 'number':
            html += `<input type="number" class="form-control" placeholder="${field.placeholder || ''}" disabled>`;
            break;
        case 'date':
            html += `<input type="date" class="form-control" disabled>`;
            break;
        case 'checkbox':
            html += `<div class="form-check">
                <input type="checkbox" class="form-check-input" disabled>
                <label class="form-check-label">${field.label}</label>
            </div>`;
            break;
        case 'dropdown':
            html += `<select class="form-select" disabled>
                <option>Choose...</option>`;
            if (field.config.options) {
                field.config.options.forEach(option => {
                    html += `<option>${option}</option>`;
                });
            }
            html += `</select>`;
            break;
        case 'file':
        case 'image':
        case 'video':
            html += `<input type="file" class="form-control" disabled>`;
            break;
        default:
            html += `<input type="text" class="form-control" placeholder="${field.placeholder || ''}" disabled>`;
    }
    
    if (field.help_text) {
        html += `<div class="form-text">${field.help_text}</div>`;
    }
    
    html += `</div>`;
    return html;
}
