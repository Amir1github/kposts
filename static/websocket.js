// WebSocket соединение
let socket = null;
let isConnected = false;
let reconnectAttempts = 0;
const maxReconnectAttempts = 5;
const reconnectDelay = 3000; // 3 секунды

// Инициализация WebSocket соединения
function initWebSocket() {
    if (socket && socket.connected) {
        return; // Уже подключены
    }

    try {
        // Создаем WebSocket соединение
        socket = io({
            transports: ['websocket', 'polling'],
            upgrade: true,
            rememberUpgrade: true,
            timeout: 20000,
            forceNew: true
        });

        // Обработчик успешного подключения
        socket.on('connect', function() {
            console.log('WebSocket подключен');
            isConnected = true;
            reconnectAttempts = 0;
            
            // Присоединяемся к комнате постов
            socket.emit('join_posts_room', {});
            
            // Присоединяемся к комнате уведомлений если пользователь авторизован
            if (currentUser && currentUser.id) {
                joinNotificationsRoom(currentUser.id);
            }
            
            // Показываем индикатор подключения
            showConnectionStatus(true);
        });

        // Обработчик отключения
        socket.on('disconnect', function() {
            console.log('WebSocket отключен');
            isConnected = false;
            showConnectionStatus(false);
            
            // Попытка переподключения
            if (reconnectAttempts < maxReconnectAttempts) {
                setTimeout(() => {
                    reconnectAttempts++;
                    console.log(`Попытка переподключения ${reconnectAttempts}/${maxReconnectAttempts}`);
                    initWebSocket();
                }, reconnectDelay);
            }
        });

        // Обработчик ошибок
        socket.on('connect_error', function(error) {
            console.error('Ошибка подключения WebSocket:', error);
            isConnected = false;
            showConnectionStatus(false);
        });

        // Обработчик новых постов
        socket.on('new_post', function(postData) {
            console.log('Получен новый пост:', postData);
            handleNewPost(postData);
        });

        // Обработчик обновлений реакций
        socket.on('reaction_updated', function(data) {
            console.log('Обновление реакций:', data);
            handleReactionUpdate(data);
        });

        // Обработчик новых комментариев
        socket.on('new_comment', function(data) {
            console.log('Новый комментарий:', data);
            handleNewComment(data);
        });

        // Обработчик удаления постов
        socket.on('post_deleted', function(data) {
            console.log('Пост удален:', data);
            handlePostDeletion(data);
        });

        // Обработчик обновлений постов
        socket.on('post_updated', function(data) {
            console.log('Пост обновлен:', data);
            handlePostUpdate(data);
        });

        // Обработчик подтверждения присоединения к комнате
        socket.on('joined_posts_room', function(data) {
            console.log('Присоединились к ленте постов:', data);
        });

        // Обработчик подтверждения выхода из комнаты
        socket.on('left_posts_room', function(data) {
            console.log('Покинули ленту постов:', data);
        });

        // Обработчик новых уведомлений
        socket.on('new_notification', function(notificationData) {
            console.log('Новое уведомление:', notificationData);
            handleNewNotification(notificationData);
        });

        // Обработчик обновлений уведомлений
        socket.on('notification_updated', function(data) {
            console.log('Уведомление обновлено:', data);
            handleNotificationUpdate(data);
        });

        // Обработчик удаления уведомлений
        socket.on('notification_deleted', function(data) {
            console.log('Уведомление удалено:', data);
            handleNotificationDeletion(data);
        });

        // Обработчик обновления счетчика уведомлений
        socket.on('notification_count_updated', function(data) {
            console.log('Счетчик уведомлений обновлен:', data);
            updateNotificationCountFromServer(data.unread_count);
        });

        // Обработчик подтверждения присоединения к уведомлениям
        socket.on('joined_notifications_room', function(data) {
            console.log('Присоединились к уведомлениям:', data);
        });

        // Обработчик подтверждения выхода из уведомлений
        socket.on('left_notifications_room', function(data) {
            console.log('Покинули уведомления:', data);
        });

    } catch (error) {
        console.error('Ошибка инициализации WebSocket:', error);
        showConnectionStatus(false);
    }
}

// Показать статус подключения
function showConnectionStatus(connected) {
    const statusElement = document.getElementById('connectionStatus');
    if (!statusElement) {
        // Создаем элемент статуса если его нет
        const status = document.createElement('div');
        status.id = 'connectionStatus';
        status.style.cssText = `
            position: fixed;
            top: 20px;
            left: 50%;
            transform: translateX(-50%) scale(0.6);
            padding: 10px 16px;
            border-radius: 20px;
            font-size: 13px;
            font-weight: 500;
            z-index: 9999;
            transition: opacity 0.4s cubic-bezier(0.34, 1.56, 0.64, 1), transform 0.4s cubic-bezier(0.34, 1.56, 0.64, 1);
            opacity: 0;
            font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif;
            box-shadow: 0 4px 20px rgba(0, 0, 0, 0.15);
            display: flex;
            align-items: center;
            gap: 8px;
            cursor: default;
            user-select: none;
            pointer-events: none;
        `;
        document.body.appendChild(status);
    }

    const status = document.getElementById('connectionStatus');
    const isDarkMode = window.matchMedia && window.matchMedia('(prefers-color-scheme: dark)').matches;
    
    // Устанавливаем начальное состояние для анимации (сверху, маленький)
    status.style.opacity = '0';
    status.style.transform = 'translate(-50%, -30px) scale(0.6)';
    
    if (connected) {
        status.innerHTML = `
            <span style="width: 6px; height: 6px; background: #22c55e; border-radius: 50%; display: inline-block; flex-shrink: 0;"></span>
            <span>Подключено</span>
        `;
        status.style.background = isDarkMode ? '#1f2937' : '#ffffff';
        status.style.color = isDarkMode ? '#9ca3af' : '#374151';
        status.style.border = isDarkMode ? '1px solid #374151' : '1px solid #e5e7eb';
    } else {
        status.innerHTML = `
            <span style="width: 6px; height: 6px; background: #ef4444; border-radius: 50%; display: inline-block; flex-shrink: 0;"></span>
            <span>Нет подключения</span>
        `;
        status.style.background = isDarkMode ? '#1f2937' : '#ffffff';
        status.style.color = isDarkMode ? '#9ca3af' : '#374151';
        status.style.border = isDarkMode ? '1px solid #374151' : '1px solid #e5e7eb';
    }
    
    // Запускаем анимацию появления через requestAnimationFrame
    requestAnimationFrame(() => {
        requestAnimationFrame(() => {
            status.style.opacity = '1';
            status.style.transform = 'translate(-50%, 0) scale(1)';
            
            // Скрываем статус через 3 секунды с красивой анимацией (уезжает вверх)
            if (connected) {
                setTimeout(() => {
                    status.style.opacity = '0';
                    status.style.transform = 'translate(-50%, -30px) scale(0.8)';
                }, 3000);
            }
        });
    });
}

// Обработка нового поста
function handleNewPost(postData) {
    // Проверяем, что мы на главной странице
    if (!document.getElementById('posts')) {
        return;
    }

    // Создаем элемент поста
    const postElement = createPostElement(postData);
    
    // Добавляем анимацию появления
    postElement.classList.add('post-appearing');
    
    // Вставляем в начало списка постов
    const postsContainer = document.getElementById('posts');
    if (postsContainer.firstChild) {
        postsContainer.insertBefore(postElement, postsContainer.firstChild);
    } else {
        postsContainer.appendChild(postElement);
    }

    // Обновляем счетчик постов
    updatePostCount();
    // Синхронизируем с сервером
    syncPostCountWithServer();
    
    // Показываем уведомление
    showNewPostNotification(postData);
}

// Обработка обновления реакций
function handleReactionUpdate(data) {
    const { post_id, reactions, user_reaction } = data;
    
    // Находим элемент поста
    const postElement = document.querySelector(`[data-post-id="${post_id}"]`);
    if (!postElement) {
        return;
    }

    // Обновляем UI реакций
    updateReactionsUI(post_id, reactions, user_reaction);
}

// Обработка нового комментария
function handleNewComment(data) {
    const { post_id, comment } = data;
    
    // Если открыто модальное окно комментариев для этого поста
    const commentsModal = document.getElementById('commentsModal');
    if (commentsModal && commentsModal.style.display === 'flex') {
        const commentsList = document.getElementById('commentsListModal');
        if (commentsList) {
            // Добавляем новый комментарий с анимацией
            addNewCommentWithAnimationModal(comment);
        }
    }
    
    // Обновляем счетчик комментариев в списке постов
    updateCommentCountInList(post_id);
}

// Обработка удаления поста
function handlePostDeletion(data) {
    const { post_id } = data;
    
    // Находим элемент поста
    const postElement = document.querySelector(`[data-post-id="${post_id}"]`);
    if (postElement) {
        // Добавляем анимацию удаления
        postElement.style.transition = 'all 0.5s cubic-bezier(0.68, -0.55, 0.265, 1.55)';
        postElement.style.transform = 'translateX(-100%) scale(0.8)';
        postElement.style.opacity = '0';
        postElement.style.marginBottom = '0';
        postElement.style.padding = '0';
        postElement.style.height = '0';
        postElement.style.overflow = 'hidden';
        
        // Удаляем элемент после анимации
        setTimeout(() => {
            postElement.remove();
            updatePostCount();
            // Синхронизируем с сервером
            syncPostCountWithServer();
        }, 500);
    }
}

// Обработка обновления поста
function handlePostUpdate(data) {
    const { post_id, update } = data;
    
    // Находим элемент поста
    const postElement = document.querySelector(`[data-post-id="${post_id}"]`);
    if (!postElement) {
        return;
    }

    // Обновляем содержимое поста
    if (update.text !== undefined) {
        const textElement = postElement.querySelector('.post-text');
        if (textElement) {
            textElement.textContent = update.text;
        }
    }
}

// Обработка нового уведомления
function handleNewNotification(notificationData) {
    // Увеличиваем счетчик уведомлений
    increaseNotificationsBadge();
    
    // Показываем уведомление в реальном времени
    showNotificationToast(notificationData);
    
    // Если открыто меню уведомлений, добавляем новое уведомление
    const notificationsList = document.getElementById('notificationsList');
    if (notificationsList && !notificationsList.classList.contains('notifications-loading')) {
        addNotificationToList(notificationData);
    }
}

// Увеличение счетчика уведомлений
function increaseNotificationsBadge() {
    const notificationsBadge = document.getElementById('notificationsBadge');
    if (notificationsBadge) {
        let currentCount = parseInt(notificationsBadge.textContent) || 0;
        currentCount++;
        console.log('Increasing notification count from', currentCount - 1, 'to', currentCount);
        
        if (currentCount > 0) {
            notificationsBadge.textContent = currentCount > 99 ? '99+' : currentCount;
            notificationsBadge.style.display = 'flex';
        } else {
            notificationsBadge.style.display = 'none';
        }
    }
}

// Уменьшение счетчика уведомлений
function decreaseNotificationsBadge() {
    const notificationsBadge = document.getElementById('notificationsBadge');
    if (notificationsBadge) {
        let currentCount = parseInt(notificationsBadge.textContent) || 0;
        const newCount = Math.max(0, currentCount - 1);
        console.log('Decreasing notification count from', currentCount, 'to', newCount);
        
        if (newCount > 0) {
            notificationsBadge.textContent = newCount > 99 ? '99+' : newCount;
            notificationsBadge.style.display = 'flex';
        } else {
            notificationsBadge.style.display = 'none';
        }
    }
}



// Обработка обновления уведомления
function handleNotificationUpdate(data) {
    const { notification_id, update } = data;
    
    // Находим элемент уведомления
    const notificationElement = document.querySelector(`[data-notification-id="${notification_id}"]`);
    if (!notificationElement) {
        return;
    }

    // Обновляем статус прочитанности
    if (update.is_read !== undefined) {
        if (update.is_read) {
            notificationElement.classList.remove('unread');
            // Уменьшаем счетчик при отметке как прочитанное
            decreaseNotificationsBadge();
        } else {
            notificationElement.classList.add('unread');
            // Увеличиваем счетчик при отметке как непрочитанное
            increaseNotificationsBadge();
        }
    }
}

// Обработка удаления уведомления
function handleNotificationDeletion(data) {
    const { notification_id } = data;
    
    // Находим элемент уведомления
    const notificationElement = document.querySelector(`[data-notification-id="${notification_id}"]`);
    if (notificationElement) {
        // Проверяем, было ли уведомление непрочитанным
        const wasUnread = notificationElement.classList.contains('unread');
        
        // Добавляем анимацию удаления
        notificationElement.style.animation = 'slideOutRight 0.3s ease-out';
        setTimeout(() => {
            notificationElement.remove();
            
            // Уменьшаем счетчик только если уведомление было непрочитанным
            if (wasUnread) {
                decreaseNotificationsBadge();
            }
        }, 300);
    }
}

// Показать уведомление как toast
function showNotificationToast(notificationData) {
    // Создаем toast уведомление
    const toast = document.createElement('div');
    toast.className = 'notification-toast';
    toast.style.cssText = `
        position: fixed;
        top: 20px;
        right: 20px;
        background: linear-gradient(135deg, #667eea 0%, #764ba2 100%);
        color: white;
        padding: 16px 20px;
        border-radius: 12px;
        box-shadow: 0 8px 32px rgba(0,0,0,0.2);
        z-index: 10001;
        max-width: 320px;
        animation: slideInRight 0.4s cubic-bezier(0.68, -0.55, 0.265, 1.55);
        cursor: pointer;
        backdrop-filter: blur(10px);
        border: 1px solid rgba(255,255,255,0.1);
        font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif;
        transition: all 0.3s ease;
    `;
    
    // Парсим содержимое уведомления
    let notificationText = 'Новое уведомление';
    try {
        const content = JSON.parse(notificationData.content);
        if (content.text) {
            notificationText = content.text;
        }
    } catch (e) {
        console.error('Ошибка парсинга уведомления:', e);
    }
    
    toast.innerHTML = `
        <div style="display: flex; align-items: center; margin-bottom: 8px;">
            <div style="background: rgba(255,255,255,0.2); border-radius: 50%; width: 32px; height: 32px; display: flex; align-items: center; justify-content: center; margin-right: 12px;">
                <span style="font-size: 16px;">🔔</span>
            </div>
            <div style="flex: 1;">
                <div style="font-weight: 600; font-size: 14px; margin-bottom: 2px;">Новое уведомление</div>
                <div style="font-size: 13px; opacity: 0.8; line-height: 1.4;">${notificationText}</div>
            </div>
        </div>
    `;
    
    // Добавляем hover эффект
    toast.addEventListener('mouseenter', () => {
        toast.style.transform = 'translateY(-2px) scale(1.02)';
        toast.style.boxShadow = '0 12px 40px rgba(0,0,0,0.25)';
    });
    
    toast.addEventListener('mouseleave', () => {
        toast.style.transform = 'translateY(0) scale(1)';
        toast.style.boxShadow = '0 8px 32px rgba(0,0,0,0.2)';
    });
    
    // Добавляем toast на страницу
    document.body.appendChild(toast);
    
    // Удаляем toast через 6 секунд
    setTimeout(() => {
        toast.style.animation = 'slideOutRight 0.4s cubic-bezier(0.68, -0.55, 0.265, 1.55)';
        setTimeout(() => {
            if (toast.parentNode) {
                toast.parentNode.removeChild(toast);
            }
        }, 400);
    }, 6000);
    
    // Клик по toast открывает уведомления
    toast.addEventListener('click', () => {
        toggleNotificationsMenu();
        toast.remove();
    });
}

// Добавить уведомление в список
function addNotificationToList(notificationData) {
    const notificationsList = document.getElementById('notificationsList');
    if (!notificationsList) {
        return;
    }
    
    // Создаем элемент уведомления
    const notificationElement = document.createElement('div');
    notificationElement.className = 'notification-item unread';
    notificationElement.setAttribute('data-notification-id', notificationData.id);
    
    // Парсим содержимое уведомления
    let notificationText = 'Новое уведомление';
    let notificationLink = '#';
    try {
        const content = JSON.parse(notificationData.content);
        if (content.text) {
            notificationText = content.text;
        }
        if (notificationData.link) {
            notificationLink = notificationData.link;
        }
    } catch (e) {
        console.error('Ошибка парсинга уведомления:', e);
    }
    
    notificationElement.innerHTML = `
        <div class="notification-avatar">
            <img src="/static/icons/user_icon.png" alt="User">
        </div>
        <div class="notification-content">
            <div class="notification-text">${notificationText}</div>
            <div class="notification-time">Только что</div>
        </div>
        <div class="notification-close" onclick="deleteNotification(event, ${notificationData.id})">×</div>
    `;
    
    // Добавляем анимацию появления
    notificationElement.classList.add('notification-appearing');
    
    // Вставляем в начало списка
    if (notificationsList.firstChild) {
        notificationsList.insertBefore(notificationElement, notificationsList.firstChild);
    } else {
        notificationsList.appendChild(notificationElement);
    }
    
    // Убираем анимацию через 600ms
    setTimeout(() => {
        notificationElement.classList.remove('notification-appearing');
    }, 600);
}

// Присоединиться к комнате уведомлений
function joinNotificationsRoom(userId) {
    if (socket && socket.connected) {
        socket.emit('join_notifications_room', { user_id: userId });
    }
}

// Покинуть комнату уведомлений
function leaveNotificationsRoom(userId) {
    if (socket && socket.connected) {
        socket.emit('leave_notifications_room', { user_id: userId });
    }
}

// Обновление счетчика уведомлений с сервера
function updateNotificationCountFromServer(count) {
    const notificationsBadge = document.getElementById('notificationsBadge');
    if (notificationsBadge) {
        console.log('Updating notification count from server:', count);
        if (count > 0) {
            notificationsBadge.textContent = count > 99 ? '99+' : count;
            notificationsBadge.style.display = 'flex';
        } else {
            notificationsBadge.style.display = 'none';
        }
    }
}

// Показать уведомление о новом посте
function showNewPostNotification(postData) {
    // Создаем уведомление
    const notification = document.createElement('div');
    notification.className = 'new-post-notification';
    notification.style.cssText = `
        position: fixed;
        top: 20px;
        right: 20px;
        background: #4ECDC4;
        color: white;
        padding: 15px 20px;
        border-radius: 8px;
        box-shadow: 0 4px 12px rgba(0,0,0,0.15);
        z-index: 10000;
        max-width: 300px;
        animation: slideInRight 0.3s ease-out;
        cursor: pointer;
    `;
    
    notification.innerHTML = `
        <div style="font-weight: bold; margin-bottom: 5px;">Новый пост</div>
        <div style="font-size: 14px; opacity: 0.9;">${postData.author}</div>
        <div style="font-size: 12px; opacity: 0.7; margin-top: 5px;">${postData.text.substring(0, 50)}${postData.text.length > 50 ? '...' : ''}</div>
    `;
    
    // Добавляем стили анимации
    const style = document.createElement('style');
    style.textContent = `
        @keyframes slideInRight {
            from { transform: translateX(100%); opacity: 0; }
            to { transform: translateX(0); opacity: 1; }
        }
        @keyframes slideOutRight {
            from { transform: translateX(0); opacity: 1; }
            to { transform: translateX(100%); opacity: 0; }
        }
    `;
    document.head.appendChild(style);
    
    // Добавляем уведомление на страницу
    document.body.appendChild(notification);
    
    // Удаляем уведомление через 5 секунд
    setTimeout(() => {
        notification.style.animation = 'slideOutRight 0.3s ease-out';
        setTimeout(() => {
            if (notification.parentNode) {
                notification.parentNode.removeChild(notification);
            }
        }, 300);
    }, 5000);
    
    // Клик по уведомлению прокручивает к посту
    notification.addEventListener('click', () => {
        const postElement = document.querySelector(`[data-post-id="${postData.id}"]`);
        if (postElement) {
            postElement.scrollIntoView({ behavior: 'smooth', block: 'center' });
            postElement.style.animation = 'highlight 2s ease-out';
        }
        notification.remove();
    });
}

// Обновить счетчик постов
function updatePostCount() {
    const postCountElement = document.getElementById('postCount');
    if (postCountElement) {
        const posts = document.querySelectorAll('[data-post-id]');
        const count = posts.length;
        postCountElement.textContent = `Всего постов: ${count}`;
        console.log('Updated post count locally:', count);
    }
}

// Синхронизация количества постов с сервером
function syncPostCountWithServer() {
    fetch('/api/posts/count')
        .then(response => response.json())
        .then(data => {
            if (data.success) {
                const postCountElement = document.getElementById('postCount');
                if (postCountElement) {
                    postCountElement.textContent = `Всего постов: ${data.count}`;
                    console.log('Synced post count with server:', data.count);
                }
            }
        })
        .catch(error => {
            console.error('Ошибка при синхронизации количества постов:', error);
        });
}

// Отключение WebSocket
function disconnectWebSocket() {
    if (socket) {
        socket.disconnect();
        socket = null;
        isConnected = false;
        showConnectionStatus(false);
    }
}

// Инициализация при загрузке страницы
document.addEventListener('DOMContentLoaded', function() {
    // Инициализируем WebSocket только на главной странице
    if (document.getElementById('posts')) {
        initWebSocket();
        // Синхронизируем количество постов с сервером при загрузке
        syncPostCountWithServer();
    }
});

// Очистка при уходе со страницы
window.addEventListener('beforeunload', function() {
    disconnectWebSocket();
}); 