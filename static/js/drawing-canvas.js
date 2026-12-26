/**
 * Drawing Canvas functionality for form annotations
 */

class DrawingCanvas {
    constructor(fieldName, canvas, baseImage = null) {
        this.fieldName = fieldName;
        this.canvas = canvas;
        this.ctx = canvas.getContext('2d');
        this.baseImage = baseImage;
        this.isDrawing = false;
        this.currentTool = 'pen';
        this.currentColor = '#000000';
        this.currentWidth = 2;
        this.paths = [];
        this.currentPath = null;
        
        this.setupCanvas();
        this.setupEventListeners();
        this.setupToolbar();
    }
    
    setupCanvas() {
        // Set canvas size based on base image if available
        if (this.baseImage) {
            const rect = this.baseImage.getBoundingClientRect();
            this.canvas.width = rect.width;
            this.canvas.height = rect.height;
            this.canvas.style.width = rect.width + 'px';
            this.canvas.style.height = rect.height + 'px';
        }
        
        // Set up canvas context
        this.ctx.lineCap = 'round';
        this.ctx.lineJoin = 'round';
        this.ctx.strokeStyle = this.currentColor;
        this.ctx.lineWidth = this.currentWidth;
    }
    
    setupEventListeners() {
        // Mouse events
        this.canvas.addEventListener('mousedown', (e) => this.startDrawing(e));
        this.canvas.addEventListener('mousemove', (e) => this.draw(e));
        this.canvas.addEventListener('mouseup', () => this.stopDrawing());
        this.canvas.addEventListener('mouseout', () => this.stopDrawing());
        
        // Touch events for mobile
        this.canvas.addEventListener('touchstart', (e) => {
            e.preventDefault();
            const touch = e.touches[0];
            const mouseEvent = new MouseEvent('mousedown', {
                clientX: touch.clientX,
                clientY: touch.clientY
            });
            this.canvas.dispatchEvent(mouseEvent);
        });
        
        this.canvas.addEventListener('touchmove', (e) => {
            e.preventDefault();
            const touch = e.touches[0];
            const mouseEvent = new MouseEvent('mousemove', {
                clientX: touch.clientX,
                clientY: touch.clientY
            });
            this.canvas.dispatchEvent(mouseEvent);
        });
        
        this.canvas.addEventListener('touchend', (e) => {
            e.preventDefault();
            const mouseEvent = new MouseEvent('mouseup', {});
            this.canvas.dispatchEvent(mouseEvent);
        });
    }
    
    setupToolbar() {
        const container = document.getElementById(`drawing-${this.fieldName}`);
        
        // Tool selection
        container.querySelectorAll('.drawing-tool').forEach(btn => {
            btn.addEventListener('click', (e) => {
                // Remove active class from all tools
                container.querySelectorAll('.drawing-tool').forEach(b => b.classList.remove('active'));
                // Add active class to clicked tool
                e.target.closest('.drawing-tool').classList.add('active');
                
                this.currentTool = e.target.closest('.drawing-tool').dataset.tool;
                this.updateCursor();
            });
        });
        
        // Color selection
        container.querySelectorAll('.color-btn').forEach(btn => {
            btn.addEventListener('click', (e) => {
                // Remove active class from all colors
                container.querySelectorAll('.color-btn').forEach(b => b.classList.remove('active'));
                // Add active class to clicked color
                e.target.classList.add('active');
                
                this.currentColor = e.target.dataset.color;
                this.ctx.strokeStyle = this.currentColor;
            });
        });
        
        // Set default active tool and color
        const defaultTool = container.querySelector('.drawing-tool[data-tool="pen"]');
        if (defaultTool) defaultTool.classList.add('active');
        
        const defaultColor = container.querySelector('.color-btn[data-color="#000000"]');
        if (defaultColor) defaultColor.classList.add('active');
    }
    
    updateCursor() {
        switch (this.currentTool) {
            case 'pen':
                this.canvas.style.cursor = 'crosshair';
                break;
            case 'highlighter':
                this.canvas.style.cursor = 'crosshair';
                break;
            case 'eraser':
                this.canvas.style.cursor = 'grab';
                break;
            case 'text':
                this.canvas.style.cursor = 'text';
                break;
            default:
                this.canvas.style.cursor = 'crosshair';
        }
    }
    
    getMousePos(e) {
        const rect = this.canvas.getBoundingClientRect();
        return {
            x: e.clientX - rect.left,
            y: e.clientY - rect.top
        };
    }
    
    startDrawing(e) {
        if (this.currentTool === 'text') {
            this.addText(e);
            return;
        }

        this.isDrawing = true;
        const pos = this.getMousePos(e);

        // Store starting position for shape tools
        this.startPos = pos;

        if (this.currentTool === 'line' || this.currentTool === 'square' || this.currentTool === 'circle') {
            // For shape tools, we'll draw temporarily and finalize on mouseup
            this.tempStartPos = pos;
        } else {
            // For freehand tools, start a path
            this.currentPath = {
                type: 'path',
                tool: this.currentTool,
                color: this.currentColor,
                width: this.currentTool === 'highlighter' ? this.currentWidth * 3 : this.currentWidth,
                points: [pos],
                data: `M ${pos.x} ${pos.y}`
            };

            this.ctx.beginPath();
            this.ctx.moveTo(pos.x, pos.y);

            // Set drawing properties based on tool
            if (this.currentTool === 'highlighter') {
                this.ctx.globalAlpha = 0.3;
                this.ctx.lineWidth = this.currentWidth * 3;
            } else if (this.currentTool === 'eraser') {
                this.ctx.globalCompositeOperation = 'destination-out';
                this.ctx.lineWidth = this.currentWidth * 2;
            } else {
                this.ctx.globalAlpha = 1;
                this.ctx.globalCompositeOperation = 'source-over';
                this.ctx.lineWidth = this.currentWidth;
            }
        }
    }
    
    draw(e) {
        if (!this.isDrawing) return;

        const pos = this.getMousePos(e);
        this.lastMousePos = pos; // Store the last mouse position

        if (this.currentTool === 'line' || this.currentTool === 'square' || this.currentTool === 'circle') {
            // Redraw everything to clear temporary shape
            this.redraw();

            // Draw temporary shape
            this.ctx.save();
            this.ctx.strokeStyle = this.currentColor;
            this.ctx.lineWidth = this.currentWidth;
            this.ctx.globalAlpha = 1;
            this.ctx.globalCompositeOperation = 'source-over';

            if (this.currentTool === 'line') {
                this.ctx.beginPath();
                this.ctx.moveTo(this.tempStartPos.x, this.tempStartPos.y);
                this.ctx.lineTo(pos.x, pos.y);
                this.ctx.stroke();
            } else if (this.currentTool === 'square') {
                const width = pos.x - this.tempStartPos.x;
                const height = pos.y - this.tempStartPos.y;
                this.ctx.strokeRect(this.tempStartPos.x, this.tempStartPos.y, width, height);
            } else if (this.currentTool === 'circle') {
                const centerX = this.tempStartPos.x;
                const centerY = this.tempStartPos.y;
                const radius = Math.sqrt(Math.pow(pos.x - centerX, 2) + Math.pow(pos.y - centerY, 2));

                this.ctx.beginPath();
                this.ctx.arc(centerX, centerY, radius, 0, 2 * Math.PI);
                this.ctx.stroke();
            }

            this.ctx.restore();
        } else {
            // Freehand drawing
            this.currentPath.points.push(pos);
            this.currentPath.data += ` L ${pos.x} ${pos.y}`;

            this.ctx.lineTo(pos.x, pos.y);
            this.ctx.stroke();
        }
    }
    
    stopDrawing() {
        if (!this.isDrawing) return;

        this.isDrawing = false;

        if (this.currentTool === 'line' || this.currentTool === 'square' || this.currentTool === 'circle') {
            // Finalize the shape using the last mouse position
            const endPos = this.lastMousePos || this.tempStartPos; // Use last known position

            if (this.currentTool === 'line') {
                const linePath = {
                    type: 'line',
                    tool: this.currentTool,
                    color: this.currentColor,
                    width: this.currentWidth,
                    x1: this.tempStartPos.x,
                    y1: this.tempStartPos.y,
                    x2: endPos.x,
                    y2: endPos.y
                };
                this.paths.push(linePath);
            } else if (this.currentTool === 'square') {
                const width = endPos.x - this.tempStartPos.x;
                const height = endPos.y - this.tempStartPos.y;
                const squarePath = {
                    type: 'rect',
                    tool: this.currentTool,
                    color: this.currentColor,
                    width: this.currentWidth,
                    x: this.tempStartPos.x,
                    y: this.tempStartPos.y,
                    width: Math.abs(width), // Use absolute value for consistent sizing
                    height: Math.abs(height)
                };
                this.paths.push(squarePath);
            } else if (this.currentTool === 'circle') {
                const centerX = this.tempStartPos.x;
                const centerY = this.tempStartPos.y;
                const radius = Math.sqrt(Math.pow(endPos.x - centerX, 2) + Math.pow(endPos.y - centerY, 2));
                const circlePath = {
                    type: 'circle',
                    tool: this.currentTool,
                    color: this.currentColor,
                    width: this.currentWidth,
                    cx: centerX,
                    cy: centerY,
                    r: radius
                };
                this.paths.push(circlePath);
            }

            // Redraw to remove temporary shape and show final shape
            this.redraw();
        } else if (this.currentPath && this.currentPath.points.length > 1) {
            this.paths.push(this.currentPath);
        }

        // Reset canvas properties
        this.ctx.globalAlpha = 1;
        this.ctx.globalCompositeOperation = 'source-over';
        this.ctx.lineWidth = this.currentWidth;

        this.currentPath = null;
        this.tempStartPos = null;

        this.updateHiddenField();
    }
    
    addText(e) {
        const pos = this.getMousePos(e);
        const text = prompt('Enter text:');
        
        if (text && text.trim()) {
            this.ctx.font = '16px Arial';
            this.ctx.fillStyle = this.currentColor;
            this.ctx.fillText(text, pos.x, pos.y);
            
            const textPath = {
                type: 'text',
                x: pos.x,
                y: pos.y,
                text: text,
                color: this.currentColor,
                fontSize: 16
            };
            
            this.paths.push(textPath);
            this.updateHiddenField();
        }
    }
    
    clear() {
        this.ctx.clearRect(0, 0, this.canvas.width, this.canvas.height);
        this.paths = [];
        this.updateHiddenField();
    }
    
    updateHiddenField() {
        const drawingData = {
            canvas_width: this.canvas.width,
            canvas_height: this.canvas.height,
            paths: this.paths
        };
        
        const hiddenField = document.getElementById(this.fieldName);
        if (hiddenField) {
            hiddenField.value = JSON.stringify(drawingData);
        }
    }
    
    loadDrawingData(data) {
        if (!data || !data.paths) return;
        
        this.paths = data.paths;
        this.redraw();
    }
    
    redraw() {
        this.ctx.clearRect(0, 0, this.canvas.width, this.canvas.height);

        this.paths.forEach(path => {
            if (path.type === 'text') {
                this.ctx.font = `${path.fontSize || 16}px Arial`;
                this.ctx.fillStyle = path.color;
                this.ctx.fillText(path.text, path.x, path.y);
            } else if (path.type === 'path') {
                this.ctx.strokeStyle = path.color;
                this.ctx.lineWidth = path.width;

                if (path.tool === 'highlighter') {
                    this.ctx.globalAlpha = 0.3;
                } else {
                    this.ctx.globalAlpha = 1;
                }

                const pathObj = new Path2D(path.data);
                this.ctx.stroke(pathObj);
            } else if (path.type === 'line') {
                this.ctx.strokeStyle = path.color;
                this.ctx.lineWidth = path.width;
                this.ctx.globalAlpha = 1;

                this.ctx.beginPath();
                this.ctx.moveTo(path.x1, path.y1);
                this.ctx.lineTo(path.x2, path.y2);
                this.ctx.stroke();
            } else if (path.type === 'rect') {
                this.ctx.strokeStyle = path.color;
                this.ctx.lineWidth = path.width;
                this.ctx.globalAlpha = 1;

                this.ctx.strokeRect(path.x, path.y, path.width, path.height);
            } else if (path.type === 'circle') {
                this.ctx.strokeStyle = path.color;
                this.ctx.lineWidth = path.width;
                this.ctx.globalAlpha = 1;

                this.ctx.beginPath();
                this.ctx.arc(path.cx, path.cy, path.r, 0, 2 * Math.PI);
                this.ctx.stroke();
            }
        });

        // Reset context
        this.ctx.globalAlpha = 1;
        this.ctx.strokeStyle = this.currentColor;
        this.ctx.lineWidth = this.currentWidth;
    }
    
    save() {
        const drawingData = {
            canvas_width: this.canvas.width,
            canvas_height: this.canvas.height,
            paths: this.paths
        };
        
        // You can implement server-side saving here
        console.log('Saving drawing data:', drawingData);
        
        // Update hidden field
        this.updateHiddenField();
        
        return drawingData;
    }
}

// Global drawing instances
const drawingInstances = {};

// Initialize drawing canvas
function initDrawingCanvas(fieldName, baseImage = null) {
    const canvas = document.getElementById(`canvas-${fieldName}`);
    if (!canvas) return;
    
    drawingInstances[fieldName] = new DrawingCanvas(fieldName, canvas, baseImage);
}

// Clear drawing
function clearDrawing(fieldName) {
    if (drawingInstances[fieldName]) {
        drawingInstances[fieldName].clear();
    }
}

// Save drawing
function saveDrawing(fieldName) {
    if (drawingInstances[fieldName]) {
        const data = drawingInstances[fieldName].save();
        
        // Show success message
        const container = document.getElementById(`drawing-${fieldName}`);
        const alert = document.createElement('div');
        alert.className = 'alert alert-success alert-dismissible fade show mt-2';
        alert.innerHTML = `
            <i class="fas fa-check-circle me-2"></i>Drawing saved successfully!
            <button type="button" class="btn-close" data-bs-dismiss="alert"></button>
        `;
        container.appendChild(alert);
        
        // Auto-dismiss after 3 seconds
        setTimeout(() => {
            if (alert.parentNode) {
                alert.remove();
            }
        }, 3000);
        
        return data;
    }
}

// Initialize all drawing canvases on page load
document.addEventListener('DOMContentLoaded', function() {
    // Initialize canvases that don't have base images
    document.querySelectorAll('canvas[id^="canvas-"]').forEach(canvas => {
        const fieldName = canvas.id.replace('canvas-', '');
        const container = document.getElementById(`drawing-${fieldName}`);
        const baseImage = container ? container.querySelector('.base-image') : null;
        
        if (!baseImage) {
            initDrawingCanvas(fieldName);
        }
    });
});

// CSS for drawing components
const drawingCSS = `
.drawing-annotation-container {
    border: 1px solid #dee2e6;
    border-radius: 0.375rem;
    padding: 1rem;
    background-color: #f8f9fa;
}

.drawing-toolbar {
    display: flex;
    align-items: center;
    flex-wrap: wrap;
    gap: 0.5rem;
}

.color-palette {
    display: flex;
    gap: 0.25rem;
}

.color-btn {
    width: 30px;
    height: 30px;
    border: 2px solid #dee2e6;
    border-radius: 50%;
    cursor: pointer;
    transition: all 0.2s;
}

.color-btn:hover,
.color-btn.active {
    border-color: #0d6efd;
    transform: scale(1.1);
}

.drawing-tool.active {
    background-color: #0d6efd;
    border-color: #0d6efd;
    color: white;
}

.drawing-canvas-container {
    display: inline-block;
    position: relative;
}

.base-image {
    pointer-events: none;
}

canvas {
    display: block;
}
`;

// Inject CSS
const drawingStyle = document.createElement('style');
drawingStyle.textContent = drawingCSS;
document.head.appendChild(drawingStyle);