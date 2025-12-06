class EnhancedFileUploader {
    constructor(options = {}) {
        this.options = {
            uploadUrl: '/posts',
            maxImageSize: 50 * 1024 * 1024, // 50MB
            maxVideoSize: 200 * 1024 * 1024, // 200MB
            allowedImageTypes: ['image/jpeg', 'image/png', 'image/gif', 'image/webp'],
            allowedVideoTypes: ['video/mp4', 'video/webm', 'video/mov', 'video/avi'],
            maxFiles: 10,
            ...options
        };
        
        this.uploadQueue = [];
        this.isUploading = false;
        this.init();
    }
    
    init() {
        this.createUploadInterface();
        this.bindEvents();
    }
    
    createUploadInterface() {
        const container = document.querySelector('.upload-container') || document.body;
        
        // Создаем интерфейс загрузки
        const uploadHTML = `
            <div class="enhanced-upload-area" id="enhancedUploadArea">
                <div class="upload-drop-zone" id="uploadDropZone">
                    <div class="upload-icon">
                        <svg width="48" height="48" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
                            <path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/>
                            <polyline points="7,10 12,15 17,10"/>
                            <line x1="12" y1="15" x2="12" y2="3"/>
                        </svg>
                    </div>
                    <div class="upload-text">
                        <h3>Загрузить файлы</h3>
                        <p>Перетащите файлы сюда или нажмите для выбора</p>
                        <div class="upload-limits">
                            <span>Изображения: до 50MB</span>
                            <span>Видео: до 200MB</span>
                        </div>
                    </div>
                    <input type="file" id="fileInput" multiple accept="image/*,video/*" style="display: none;">
                </div>
                
                <div class="upload-progress" id="uploadProgress" style="display: none;">
                    <div class="progress-header">
                        <h4>Загрузка файлов</h4>
                        <button class="cancel-upload" id="cancelUpload">Отменить</button>
                    </div>
                    <div class="progress-bar-container">
                        <div class="progress-bar" id="progressBar">
                            <div class="progress-fill" id="progressFill"></div>
                        </div>
                        <div class="progress-text" id="progressText">0%</div>
                    </div>
                    <div class="upload-status" id="uploadStatus"></div>
                </div>
                
                <div class="file-preview" id="filePreview"></div>
            </div>
        `;
        
        container.insertAdjacentHTML('beforeend', uploadHTML);
        
        // Добавляем стили
        this.addStyles();
    }
    
    addStyles() {
        const styles = `
            <style>
                .enhanced-upload-area {
                    margin: 20px 0;
                    font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif;
                }
                
                .upload-drop-zone {
                    border: 2px dashed #ddd;
                    border-radius: 12px;
                    padding: 40px 20px;
                    text-align: center;
                    background: #fafafa;
                    transition: all 0.3s ease;
                    cursor: pointer;
                    position: relative;
                }
                
                .upload-drop-zone:hover {
                    border-color: #007bff;
                    background: #f8f9ff;
                }
                
                .upload-drop-zone.dragover {
                    border-color: #007bff;
                    background: #e3f2fd;
                    transform: scale(1.02);
                }
                
                .upload-icon {
                    margin-bottom: 16px;
                    color: #666;
                }
                
                .upload-text h3 {
                    margin: 0 0 8px 0;
                    color: #333;
                    font-size: 18px;
                    font-weight: 600;
                }
                
                .upload-text p {
                    margin: 0 0 16px 0;
                    color: #666;
                    font-size: 14px;
                }
                
                .upload-limits {
                    display: flex;
                    justify-content: center;
                    gap: 20px;
                    font-size: 12px;
                    color: #888;
                }
                
                .upload-progress {
                    margin-top: 20px;
                    padding: 20px;
                    background: #fff;
                    border-radius: 8px;
                    box-shadow: 0 2px 8px rgba(0,0,0,0.1);
                }
                
                .progress-header {
                    display: flex;
                    justify-content: space-between;
                    align-items: center;
                    margin-bottom: 16px;
                }
                
                .progress-header h4 {
                    margin: 0;
                    color: #333;
                    font-size: 16px;
                    font-weight: 600;
                }
                
                .cancel-upload {
                    background: #dc3545;
                    color: white;
                    border: none;
                    padding: 8px 16px;
                    border-radius: 6px;
                    cursor: pointer;
                    font-size: 14px;
                    transition: background 0.2s;
                }
                
                .cancel-upload:hover {
                    background: #c82333;
                }
                
                .progress-bar-container {
                    position: relative;
                    margin-bottom: 12px;
                }
                
                .progress-bar {
                    width: 100%;
                    height: 8px;
                    background: #e9ecef;
                    border-radius: 4px;
                    overflow: hidden;
                }
                
                .progress-fill {
                    height: 100%;
                    background: linear-gradient(90deg, #007bff, #0056b3);
                    width: 0%;
                    transition: width 0.3s ease;
                }
                
                .progress-text {
                    position: absolute;
                    top: -20px;
                    right: 0;
                    font-size: 12px;
                    color: #666;
                    font-weight: 500;
                }
                
                .upload-status {
                    font-size: 14px;
                    color: #666;
                    line-height: 1.4;
                }
                
                .file-preview {
                    margin-top: 20px;
                    display: grid;
                    grid-template-columns: repeat(auto-fill, minmax(150px, 1fr));
                    gap: 12px;
                }
                
                .file-item {
                    position: relative;
                    border-radius: 8px;
                    overflow: hidden;
                    background: #fff;
                    box-shadow: 0 2px 4px rgba(0,0,0,0.1);
                }
                
                .file-item img,
                .file-item video {
                    width: 100%;
                    height: 120px;
                    object-fit: cover;
                }
                
                .file-item .file-info {
                    padding: 8px;
                    font-size: 12px;
                    color: #666;
                }
                
                .file-item .remove-file {
                    position: absolute;
                    top: 4px;
                    right: 4px;
                    background: rgba(220, 53, 69, 0.9);
                    color: white;
                    border: none;
                    border-radius: 50%;
                    width: 24px;
                    height: 24px;
                    cursor: pointer;
                    font-size: 12px;
                    display: flex;
                    align-items: center;
                    justify-content: center;
                }
                
                .notification {
                    position: fixed;
                    top: 20px;
                    right: 20px;
                    padding: 16px 20px;
                    border-radius: 8px;
                    color: white;
                    font-weight: 500;
                    z-index: 1000;
                    transform: translateX(100%);
                    transition: transform 0.3s ease;
                }
                
                .notification.show {
                    transform: translateX(0);
                }
                
                .notification.success {
                    background: #28a745;
                }
                
                .notification.error {
                    background: #dc3545;
                }
                
                .notification.warning {
                    background: #ffc107;
                    color: #333;
                }
            </style>
        `;
        
        document.head.insertAdjacentHTML('beforeend', styles);
    }
    
    bindEvents() {
        const dropZone = document.getElementById('uploadDropZone');
        const fileInput = document.getElementById('fileInput');
        const cancelBtn = document.getElementById('cancelUpload');
        
        // Клик по зоне загрузки
        dropZone.addEventListener('click', () => fileInput.click());
        
        // Drag and drop события
        dropZone.addEventListener('dragover', (e) => {
            e.preventDefault();
            dropZone.classList.add('dragover');
        });
        
        dropZone.addEventListener('dragleave', () => {
            dropZone.classList.remove('dragover');
        });
        
        dropZone.addEventListener('drop', (e) => {
            e.preventDefault();
            dropZone.classList.remove('dragover');
            const files = Array.from(e.dataTransfer.files);
            this.handleFiles(files);
        });
        
        // Выбор файлов через input
        fileInput.addEventListener('change', (e) => {
            const files = Array.from(e.target.files);
            this.handleFiles(files);
        });
        
        // Отмена загрузки
        cancelBtn.addEventListener('click', () => {
            this.cancelUpload();
        });
    }
    
    handleFiles(files) {
        const validFiles = [];
        const errors = [];
        
        // Валидация файлов
        files.forEach(file => {
            const validation = this.validateFile(file);
            if (validation.valid) {
                validFiles.push(file);
            } else {
                errors.push(validation.error);
            }
        });
        
        // Показываем ошибки
        errors.forEach(error => {
            this.showNotification(error, 'error');
        });
        
        // Добавляем валидные файлы в очередь
        if (validFiles.length > 0) {
            this.addToUploadQueue(validFiles);
        }
    }
    
    validateFile(file) {
        // Проверка размера
        const isImage = file.type.startsWith('image/');
        const isVideo = file.type.startsWith('video/');
        
        if (!isImage && !isVideo) {
            return {
                valid: false,
                error: `Файл "${file.name}" имеет неподдерживаемый формат`
            };
        }
        
        const maxSize = isImage ? this.options.maxImageSize : this.options.maxVideoSize;
        if (file.size > maxSize) {
            const maxSizeMB = maxSize / (1024 * 1024);
            return {
                valid: false,
                error: `Файл "${file.name}" слишком большой (максимум ${maxSizeMB}MB)`
            };
        }
        
        // Проверка типа файла
        const allowedTypes = isImage ? this.options.allowedImageTypes : this.options.allowedVideoTypes;
        if (!allowedTypes.includes(file.type)) {
            return {
                valid: false,
                error: `Файл "${file.name}" имеет неподдерживаемый формат`
            };
        }
        
        return { valid: true };
    }
    
    addToUploadQueue(files) {
        files.forEach(file => {
            this.uploadQueue.push(file);
            this.createFilePreview(file);
        });
        
        this.showNotification(`Добавлено ${files.length} файлов в очередь загрузки`, 'success');
    }
    
    createFilePreview(file) {
        const preview = document.getElementById('filePreview');
        const fileItem = document.createElement('div');
        fileItem.className = 'file-item';
        fileItem.dataset.filename = file.name;
        
        const isImage = file.type.startsWith('image/');
        const isVideo = file.type.startsWith('video/');
        
        let mediaElement;
        if (isImage) {
            mediaElement = document.createElement('img');
            mediaElement.src = URL.createObjectURL(file);
        } else if (isVideo) {
            mediaElement = document.createElement('video');
            mediaElement.src = URL.createObjectURL(file);
            mediaElement.muted = true;
        }
        
        const fileInfo = document.createElement('div');
        fileInfo.className = 'file-info';
        fileInfo.textContent = `${file.name} (${this.formatFileSize(file.size)})`;
        
        const removeBtn = document.createElement('button');
        removeBtn.className = 'remove-file';
        removeBtn.innerHTML = '×';
        removeBtn.onclick = () => this.removeFile(file.name);
        
        fileItem.appendChild(mediaElement);
        fileItem.appendChild(fileInfo);
        fileItem.appendChild(removeBtn);
        preview.appendChild(fileItem);
    }
    
    removeFile(filename) {
        // Удаляем из очереди
        this.uploadQueue = this.uploadQueue.filter(file => file.name !== filename);
        
        // Удаляем превью
        const fileItem = document.querySelector(`[data-filename="${filename}"]`);
        if (fileItem) {
            fileItem.remove();
        }
        
        this.showNotification(`Файл "${filename}" удален из очереди`, 'warning');
    }
    
    async uploadFiles(postText) {
        if (this.uploadQueue.length === 0) {
            this.showNotification('Нет файлов для загрузки', 'warning');
            return false;
        }
        
        this.isUploading = true;
        this.showUploadProgress();
        
        const formData = new FormData();
        formData.append('postText', postText);
        
        this.uploadQueue.forEach(file => {
            formData.append('mediaFiles', file);
        });
        
        try {
            const xhr = new XMLHttpRequest();
            
            // Отслеживание прогресса
            xhr.upload.addEventListener('progress', (e) => {
                if (e.lengthComputable) {
                    const percent = Math.round((e.loaded / e.total) * 100);
                    this.updateProgress(percent, e.loaded, e.total);
                }
            });
            
            // Обработка ответа
            xhr.addEventListener('load', () => {
                if (xhr.status === 200 || xhr.status === 201) {
                    const response = JSON.parse(xhr.responseText);
                    this.handleUploadSuccess(response);
                } else {
                    this.handleUploadError(xhr);
                }
            });
            
            xhr.addEventListener('error', () => {
                this.handleUploadError(xhr);
            });
            
            // Отмена загрузки
            this.currentXhr = xhr;
            
            xhr.open('POST', this.options.uploadUrl);
            xhr.send(formData);
            
        } catch (error) {
            this.handleUploadError({ status: 0, responseText: error.message });
        }
    }
    
    updateProgress(percent, loaded, total) {
        const progressFill = document.getElementById('progressFill');
        const progressText = document.getElementById('progressText');
        const uploadStatus = document.getElementById('uploadStatus');
        
        progressFill.style.width = `${percent}%`;
        progressText.textContent = `${percent}%`;
        
        const loadedMB = (loaded / (1024 * 1024)).toFixed(1);
        const totalMB = (total / (1024 * 1024)).toFixed(1);
        uploadStatus.textContent = `Загружено ${loadedMB}MB из ${totalMB}MB`;
    }
    
    showUploadProgress() {
        document.getElementById('uploadProgress').style.display = 'block';
        document.getElementById('uploadDropZone').style.display = 'none';
    }
    
    hideUploadProgress() {
        document.getElementById('uploadProgress').style.display = 'none';
        document.getElementById('uploadDropZone').style.display = 'block';
        document.getElementById('progressFill').style.width = '0%';
        document.getElementById('progressText').textContent = '0%';
        document.getElementById('uploadStatus').textContent = '';
    }
    
    handleUploadSuccess(response) {
        this.isUploading = false;
        this.hideUploadProgress();
        this.clearUploadQueue();
        
        if (response.success) {
            this.showNotification('Файлы успешно загружены!', 'success');
            // Здесь можно добавить логику для отображения поста
            if (typeof this.options.onSuccess === 'function') {
                this.options.onSuccess(response);
            }
        } else {
            this.showNotification(response.error || 'Ошибка загрузки', 'error');
        }
    }
    
    handleUploadError(xhr) {
        this.isUploading = false;
        this.hideUploadProgress();
        
        let errorMessage = 'Ошибка загрузки файлов';
        
        try {
            const response = JSON.parse(xhr.responseText);
            errorMessage = response.error || errorMessage;
        } catch (e) {
            if (xhr.status === 413) {
                errorMessage = 'Файл слишком большой. Максимальный размер: 50MB для изображений, 200MB для видео';
            } else if (xhr.status === 0) {
                errorMessage = 'Ошибка сети. Проверьте подключение к интернету';
            }
        }
        
        this.showNotification(errorMessage, 'error');
    }
    
    cancelUpload() {
        if (this.currentXhr) {
            this.currentXhr.abort();
        }
        
        this.isUploading = false;
        this.hideUploadProgress();
        this.showNotification('Загрузка отменена', 'warning');
    }
    
    clearUploadQueue() {
        this.uploadQueue = [];
        document.getElementById('filePreview').innerHTML = '';
    }
    
    showNotification(message, type = 'info') {
        const notification = document.createElement('div');
        notification.className = `notification ${type}`;
        notification.textContent = message;
        
        document.body.appendChild(notification);
        
        // Показываем уведомление
        setTimeout(() => notification.classList.add('show'), 100);
        
        // Удаляем через 5 секунд
        setTimeout(() => {
            notification.classList.remove('show');
            setTimeout(() => notification.remove(), 300);
        }, 5000);
    }
    
    formatFileSize(bytes) {
        if (bytes === 0) return '0 Bytes';
        
        const k = 1024;
        const sizes = ['Bytes', 'KB', 'MB', 'GB'];
        const i = Math.floor(Math.log(bytes) / Math.log(k));
        
        return parseFloat((bytes / Math.pow(k, i)).toFixed(2)) + ' ' + sizes[i];
    }
    
    // Публичные методы
    getUploadQueue() {
        return this.uploadQueue;
    }
    
    clearQueue() {
        this.clearUploadQueue();
    }
    
    isUploading() {
        return this.isUploading;
    }
}

// Инициализация загрузчика при загрузке страницы
document.addEventListener('DOMContentLoaded', () => {
    window.fileUploader = new EnhancedFileUploader({
        onSuccess: (response) => {
            console.log('Upload successful:', response);
            // Здесь можно добавить логику для обновления интерфейса
        }
    });
}); 