// JS: сжатие изображений перед отправкой и прогресс-бар
// Подключи этот скрипт в index.html или settings.html

function resizeImage(file, maxWidth = 1920, maxSizeMB = 5, quality = 0.85) {
    return new Promise((resolve, reject) => {
        if (!file.type.startsWith('image/')) return resolve(file);
        const img = new Image();
        const reader = new FileReader();
        reader.onload = e => {
            img.onload = () => {
                let width = img.width;
                let height = img.height;
                if (width > maxWidth) {
                    height = Math.round(height * (maxWidth / width));
                    width = maxWidth;
                }
                const canvas = document.createElement('canvas');
                canvas.width = width;
                canvas.height = height;
                const ctx = canvas.getContext('2d');
                ctx.drawImage(img, 0, 0, width, height);
                canvas.toBlob(blob => {
                    if (blob.size > maxSizeMB * 1024 * 1024) {
                        // Если всё равно больше — уменьшаем качество
                        canvas.toBlob(blob2 => resolve(blob2), 'image/jpeg', 0.7);
                    } else {
                        resolve(blob);
                    }
                }, 'image/jpeg', quality);
            };
            img.onerror = () => resolve(file);
            img.src = e.target.result;
        };
        reader.onerror = () => resolve(file);
        reader.readAsDataURL(file);
    });
}

document.addEventListener('DOMContentLoaded', function() {
    const postForm = document.getElementById('postForm');
    const progressBar = document.getElementById('uploadProgress');
    const progressContainer = document.getElementById('progressContainer');
    const postButton = document.getElementById('postButton');
    const errorMsg = document.getElementById('uploadError');
    const imageInput = postForm ? postForm.querySelector('input[type=file][name="imageFiles"]') : null;

    if (!postForm || !imageInput) return;

    postForm.addEventListener('submit', async function(e) {
        e.preventDefault();
        errorMsg.textContent = '';
        progressBar.value = 0;
        progressContainer.style.display = 'block';
        postButton.disabled = true;

        const formData = new FormData(postForm);
        // Сжимаем изображения
        const files = Array.from(imageInput.files);
        for (let i = 0; i < files.length; i++) {
            let file = files[i];
            if (file.size > 5 * 1024 * 1024 || file.type !== 'image/jpeg') {
                file = await resizeImage(file);
            }
            formData.delete('imageFiles'); // удаляем все
            // добавляем по одному (если несколько файлов)
            files.forEach(async (f, idx) => {
                let toSend = f;
                if (idx === i) toSend = file;
                formData.append('imageFiles', toSend, toSend.name || `image${idx}.jpg`);
            });
        }

        const xhr = new XMLHttpRequest();
        xhr.open('POST', '/posts', true);

        xhr.upload.onprogress = function(e) {
            if (e.lengthComputable) {
                const percent = (e.loaded / e.total) * 100;
                progressBar.value = percent;
            }
        };

        xhr.onload = function() {
            postButton.disabled = false;
            progressContainer.style.display = 'none';
            if (xhr.status === 201) {
                postForm.reset();
                alert('Пост опубликован!');
            } else {
                try {
                    const resp = JSON.parse(xhr.responseText);
                    errorMsg.textContent = resp.error || 'Ошибка загрузки';
                } catch {
                    errorMsg.textContent = 'Ошибка загрузки';
                }
            }
        };

        xhr.onerror = function() {
            postButton.disabled = false;
            progressContainer.style.display = 'none';
            errorMsg.textContent = 'Ошибка сети';
        };

        xhr.send(formData);
    });
});
