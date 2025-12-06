// Улучшенный скрипт для загрузки файлов с прогресс-баром
class FileUploader {
    constructor() {
        this.uploadQueue = [];
        this.isUploading = false;
        this.maxImageSize = 50 * 1024 * 1024; // 50MB
        this.maxVideoSize = 200 * 1024 * 1024; // 200MB
        this.allowedImageTypes = ['image/jpeg', 'image/jpg', 'image/png', 'image/gif', 'image/webp'];
        this.allowedVideoTypes = ['video/mp4', 'video/webm', 'video/mov', 'video/avi'];
        
        this.init();
    }

    init() {
        this.createUploadUI();
        this.bindEvents();
    }

    createUploadUI() {
        // Создаем контейнер для прогресс-бара
        const progressContainer = document.createElement('div');
        progressContainer.id = 'upload-progress-container';
        progressContainer.style.cssText = `
            position: fixed;
            top: 20px;
            right: 20px;
            width: 300px;
            background: #fff;
            border-radius: 10px;
            box-shadow: 0 4px 20px rgba(0,0,0,0.15);
            z-index: 10000;
            display: none;
            border: 1px solid #e0e0e0;
        `;

        progressContainer.innerHTML = `
            <div style="padding: 15px;">
                <div style="display: flex; justify-content: space-between; align-items: center; margin-bottom: 10px;">
                    <h4 style="margin: 0; color: #333; font-size: 14px;">Загрузка файлов</h4>
                    <button id="close-progress" style="background: none; border: none; font-size: 18px; cursor: pointer; color: #666;">×</button>
                </div>
                <div id="upload-progress-list"></div>
            </div>
        `;

        document.body.appendChild(progressContainer);

        // Обработчик закрытия
        document.getElementById('close-progress').addEventListener('click', () => {
            progressContainer.style.display = 'none';
        });
    }

    bindEvents() {
        // Находим кнопку загрузки файлов
        const fileInput = document.querySelector('input[type="file"]');
        if (fileInput) {
            fileInput.addEventListener('change', (e) => this.handleFileSelection(e));
        }

        // Находим форму поста
        const postForm = document.querySelector('form');
        if (postForm) {
            postForm.addEventListener('submit', (e) => this.handleFormSubmit(e));
        }
    }

    handleFileSelection(event) {
        const files = Array.from(event.target.files);
        
        files.forEach(file => {
            const validation = this.validateFile(file);
            if (validation.isValid) {
                this.addToUploadQueue(file);
            } else {
                this.showError(validation.error);
            }
        });
    }

    validateFile(file) {
        const isImage = this.allowedImageTypes.includes(file.type);
        const isVideo = this.allowedVideoTypes.includes(file.type);

        if (!isImage && !isVideo) {
            return {
                isValid: false,
                error: `Неподдерживаемый тип файла: ${file.name}. Поддерживаются: изображения (JPG, PNG, GIF, WebP) и видео (MP4, WebM, MOV, AVI)`
            };
        }

        const maxSize = isImage ? this.maxImageSize : this.maxVideoSize;
        if (file.size > maxSize) {
            const maxSizeMB = maxSize / (1024 * 1024);
            return {
                isValid: false,
                error: `Файл ${file.name} слишком большой. Максимальный размер: ${maxSizeMB}MB`
            };
        }

        return { isValid: true };
    }

    addToUploadQueue(file) {
        this.uploadQueue.push(file);
        this.updateUploadUI();
    }

    updateUploadUI() {
        const container = document.getElementById('upload-progress-container');
        const list = document.getElementById('upload-progress-list');
        
        if (this.uploadQueue.length > 0) {
            container.style.display = 'block';
            
            list.innerHTML = this.uploadQueue.map((file, index) => `
                <div class="upload-item" data-index="${index}" style="margin-bottom: 10px; padding: 10px; background: #f8f9fa; border-radius: 5px;">
                    <div style="display: flex; justify-content: space-between; align-items: center; margin-bottom: 5px;">
                        <span style="font-size: 12px; color: #666;">${file.name}</span>
                        <span class="file-size" style="font-size: 11px; color: #999;">${this.formatFileSize(file.size)}</span>
                    </div>
                    <div class="progress-bar" style="width: 100%; height: 4px; background: #e0e0e0; border-radius: 2px; overflow: hidden;">
                        <div class="progress-fill" style="width: 0%; height: 100%; background: linear-gradient(90deg, #4CAF50, #45a049); transition: width 0.3s ease;"></div>
                    </div>
                    <div class="progress-text" style="font-size: 11px; color: #666; margin-top: 3px;">Готов к загрузке</div>
                </div>
            `).join('');
        } else {
            container.style.display = 'none';
        }
    }

    formatFileSize(bytes) {
        if (bytes === 0) return '0 Bytes';
        const k = 1024;
        const sizes = ['Bytes', 'KB', 'MB', 'GB'];
        const i = Math.floor(Math.log(bytes) / Math.log(k));
        return parseFloat((bytes / Math.pow(k, i)).toFixed(2)) + ' ' + sizes[i];
    }

    async handleFormSubmit(event) {
        event.preventDefault();
        
        if (this.uploadQueue.length === 0) {
            // Обычная отправка формы без файлов
            this.submitForm(event.target);
            return;
        }

        // Загружаем файлы с прогресс-баром
        await this.uploadFilesWithProgress();
    }

    async uploadFilesWithProgress() {
        this.isUploading = true;
        
        const formData = new FormData();
        const postText = document.querySelector('textarea[name="postText"], input[name="postText"]')?.value || '';
        formData.append('postText', postText);

        // Добавляем файлы в FormData
        this.uploadQueue.forEach((file, index) => {
            formData.append('mediaFiles', file);
        });

        try {
            const xhr = new XMLHttpRequest();
            
            // Отслеживаем прогресс
            xhr.upload.addEventListener('progress', (e) => {
                if (e.lengthComputable) {
                    const percentComplete = (e.loaded / e.total) * 100;
                    this.updateProgress(percentComplete);
                }
            });

            // Обрабатываем ответ
            xhr.addEventListener('load', () => {
                if (xhr.status === 201) {
                    this.showSuccess('Пост успешно опубликован!');
                    this.resetUploadQueue();
                    this.refreshPosts();
                } else {
                    try {
                        const response = JSON.parse(xhr.responseText);
                        this.showError(response.error || 'Ошибка при публикации поста');
                    } catch {
                        this.showError('Ошибка при публикации поста');
                    }
                }
                this.isUploading = false;
            });

            xhr.addEventListener('error', () => {
                this.showError('Ошибка сети при загрузке файлов');
                this.isUploading = false;
            });

            // Отправляем запрос
            xhr.open('POST', '/posts');
            xhr.send(formData);

        } catch (error) {
            this.showError('Ошибка при загрузке файлов: ' + error.message);
            this.isUploading = false;
        }
    }

    updateProgress(percent) {
        const progressItems = document.querySelectorAll('.upload-item');
        progressItems.forEach(item => {
            const progressFill = item.querySelector('.progress-fill');
            const progressText = item.querySelector('.progress-text');
            
            progressFill.style.width = percent + '%';
            progressText.textContent = `Загружено: ${Math.round(percent)}%`;
        });
    }

    resetUploadQueue() {
        this.uploadQueue = [];
        this.updateUploadUI();
        
        // Очищаем input файлов
        const fileInput = document.querySelector('input[type="file"]');
        if (fileInput) {
            fileInput.value = '';
        }
    }

    showSuccess(message) {
        this.showNotification(message, 'success');
    }

    showError(message) {
        this.showNotification(message, 'error');
    }

    showNotification(message, type) {
        const notification = document.createElement('div');
        notification.style.cssText = `
            position: fixed;
            top: 20px;
            left: 50%;
            transform: translateX(-50%);
            padding: 15px 20px;
            border-radius: 5px;
            color: white;
            font-weight: 500;
            z-index: 10001;
            background: ${type === 'success' ? '#4CAF50' : '#f44336'};
            box-shadow: 0 4px 20px rgba(0,0,0,0.15);
        `;
        notification.textContent = message;

        document.body.appendChild(notification);

        setTimeout(() => {
            notification.remove();
        }, 5000);
    }

    refreshPosts() {
        // Обновляем список постов если есть такая функция
        if (typeof loadPosts === 'function') {
            loadPosts();
        } else {
            // Просто перезагружаем страницу
            window.location.reload();
        }
    }

    submitForm(form) {
        // Обычная отправка формы без файлов
        const formData = new FormData(form);
        
        fetch('/posts', {
            method: 'POST',
            body: formData
        })
        .then(response => response.json())
        .then(data => {
            if (data.success) {
                this.showSuccess('Пост успешно опубликован!');
                this.refreshPosts();
            } else {
                this.showError(data.error || 'Ошибка при публикации поста');
            }
        })
        .catch(error => {
            this.showError('Ошибка при публикации поста');
        });
    }
}

// Инициализируем загрузчик при загрузке страницы
document.addEventListener('DOMContentLoaded', () => {
    new FileUploader();
}); 