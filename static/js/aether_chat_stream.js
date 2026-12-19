/**
 * AetherSpace Shared Chat Stream Engine (Channels & Direct Messages)
 *
 * Handles:
 * - WebSocket lifecycle with bounded exponential backoff and terminal-code stop
 * - Reconnect and visibility-aware missed-message catch-up (CHAT-02)
 * - Accurate transport state & visibility-gated fallback polling (CHAT-03, DEP-HB)
 * - Client correlation IDs, confirmed rejection vs uncertain delivery, safe retry (CHAT-05)
 * - AJAX HTTP fallback with live-message deduplication by persisted ID (CHAT-01, CHAT-04)
 * - Reaction update rendering & optimistic revert on authorization/validation rejection (CHAT-06)
 */
(function () {
    'use strict';

    const TERMINAL_WS_CODES = new Set([4000, 4001, 4003]);
    const ACK_TIMEOUT_MS = 10000;
    const POLL_INTERVAL_MS = 2500;
    const CHAT_ALLOWED_TAGS = new Set([
        'P', 'STRONG', 'B', 'EM', 'I', 'U', 'S', 'STRIKE', 'DEL', 'CODE', 'PRE',
        'BLOCKQUOTE', 'UL', 'OL', 'LI', 'A', 'BR', 'SPAN', 'INPUT', 'DIV',
        'H1', 'H2', 'H3', 'H4', 'H5', 'H6', 'HR',
        'TABLE', 'THEAD', 'TBODY', 'TFOOT', 'TR', 'TH', 'TD'
    ]);
    const CHAT_DROP_SUBTREE_TAGS = new Set([
        'SCRIPT', 'STYLE', 'IFRAME', 'OBJECT', 'EMBED', 'SVG', 'MATH',
        'NOSCRIPT', 'TEMPLATE', 'TEXTAREA', 'XMP', 'META', 'LINK', 'BASE'
    ]);
    const CHAT_ALLOWED_ATTRS = {
        A: new Set(['href', 'title', 'target', 'rel', 'class']),
        SPAN: new Set(['class', 'data-contributor-id', 'data-user-id', 'data-user-hover', 'data-user-name', 'data-workspace-slug']),
        INPUT: new Set(['type', 'checked', 'disabled', 'class']),
        TH: new Set(['align', 'class']),
        TD: new Set(['align', 'class'])
    };
    const CHAT_COMMON_CLASS_TAGS = new Set([
        'LI', 'UL', 'OL', 'DIV', 'BLOCKQUOTE', 'H1', 'H2', 'H3', 'H4', 'H5', 'H6',
        'P', 'HR', 'DEL', 'TABLE', 'CODE', 'PRE'
    ]);

    function isSafeChatHref(rawHref) {
        const val = String(rawHref || '').trim();
        if (!val) return false;
        if (val.startsWith('/') && !val.startsWith('//') && !val.startsWith('/\\')) {
            return true;
        }
        try {
            const parsed = new URL(val, window.location.origin);
            return parsed.protocol === 'http:' || parsed.protocol === 'https:' || parsed.protocol === 'mailto:';
        } catch (e) {
            return false;
        }
    }

    function sanitizeChatHtmlFragment(rawHtml) {
        const fragment = document.createDocumentFragment();
        const htmlStr = String(rawHtml || '');
        if (!htmlStr) return fragment;

        const parsed = new DOMParser().parseFromString(htmlStr, 'text/html');
        if (!parsed || !parsed.body) return fragment;

        function appendSanitizedChildren(sourceParent, targetParent) {
            for (const child of Array.from(sourceParent.childNodes)) {
                if (child.nodeType === Node.TEXT_NODE) {
                    targetParent.appendChild(document.createTextNode(child.textContent || ''));
                    continue;
                }
                if (child.nodeType !== Node.ELEMENT_NODE) {
                    continue;
                }
                const tag = (child.tagName || '').toUpperCase();
                if (CHAT_DROP_SUBTREE_TAGS.has(tag)) {
                    continue;
                }
                if (!CHAT_ALLOWED_TAGS.has(tag)) {
                    appendSanitizedChildren(child, targetParent);
                    continue;
                }

                const cleanEl = document.createElement(tag.toLowerCase());
                const allowedSet = CHAT_ALLOWED_ATTRS[tag] || (CHAT_COMMON_CLASS_TAGS.has(tag) ? new Set(['class']) : null);
                if (allowedSet) {
                    for (const attr of Array.from(child.attributes)) {
                        const attrName = attr.name.toLowerCase();
                        if (attrName.startsWith('on') || !allowedSet.has(attrName)) {
                            continue;
                        }
                        if (tag === 'A' && attrName === 'href') {
                            if (isSafeChatHref(attr.value)) {
                                cleanEl.setAttribute('href', attr.value);
                            }
                            continue;
                        }
                        if (tag === 'INPUT') {
                            if (attrName === 'type' && attr.value.toLowerCase() !== 'checkbox') {
                                continue;
                            }
                            if (attrName === 'disabled') {
                                cleanEl.setAttribute('disabled', 'disabled');
                                continue;
                            }
                            if (attrName === 'checked') {
                                cleanEl.setAttribute('checked', 'checked');
                                continue;
                            }
                        }
                        if ((tag === 'TH' || tag === 'TD') && attrName === 'align') {
                            const alignVal = attr.value.toLowerCase();
                            if (alignVal === 'left' || alignVal === 'center' || alignVal === 'right' || alignVal === 'justify') {
                                cleanEl.setAttribute('align', alignVal);
                            }
                            continue;
                        }
                        cleanEl.setAttribute(attrName, attr.value);
                    }
                    if (tag === 'A' && cleanEl.getAttribute('target') === '_blank') {
                        cleanEl.setAttribute('rel', 'noopener noreferrer');
                    }
                    if (tag === 'INPUT') {
                        cleanEl.setAttribute('type', 'checkbox');
                        cleanEl.setAttribute('disabled', 'disabled');
                    }
                }
                appendSanitizedChildren(child, cleanEl);
                targetParent.appendChild(cleanEl);
            }
        }

        appendSanitizedChildren(parsed.body, fragment);
        return fragment;
    }

    function resolveAvatarUrl(raw) {
        const val = String(raw || '').trim();
        if (!val || val.startsWith('preset:')) return '';
        if (val.startsWith('http') || val.startsWith('/')) return val;
        return '/media/' + val;
    }

    function formatSidebarPreview(content, attachments) {
        const text = String(content || '').trim();
        const attCount = Array.isArray(attachments)
            ? attachments.length
            : (typeof attachments === 'number' ? attachments : (attachments ? 1 : 0));
        if (!text && attCount > 0) {
            return attCount === 1 ? 'Shared a file' : `Shared ${attCount} files`;
        }
        if (text.startsWith('CALL_ENDED:')) return 'Call ended';
        if (text.startsWith('CALL_INVITE:')) {
            const raw = text.slice('CALL_INVITE:'.length).trim();
            const parts = raw.includes('|') ? raw.split('|') : raw.split(':');
            const mode = (parts[1] || 'VIDEO').trim().toUpperCase();
            const title = (raw.includes('|') ? parts[2] : parts.slice(2).join(':')) || 'Quick Meeting';
            const prefix = mode === 'VIDEO' ? 'Video Call' : 'Audio Call';
            const summary = `${prefix}: ${title.trim()}`;
            return summary.length > 28 ? summary.slice(0, 27) + '…' : summary;
        }
        const plain = text
            .replace(/@\[([^\]]{1,80})\]\([a-zA-Z0-9_-]{1,64}\)/g, '@$1')
            .replace(/\s+/g, ' ')
            .trim();
        return plain.length > 28 ? plain.slice(0, 27) + '…' : plain;
    }

    function createStreamMixin(mode, config) {
        const isChannel = mode === 'channel';

        return {
            currentUserId: config.currentUserId ? String(config.currentUserId) : '',
            currentUserInitial: config.currentUserInitial || '?',
            currentUserAvatar: resolveAvatarUrl(config.currentUserAvatar || ''),
            wsConnected: false,
            connectionState: 'connecting', // 'connecting' | 'live' | 'reconnecting' | 'polling' | 'offline'
            pollingActive: false,
            isFetchingMissed: false,
            isHttpSending: false,
            httpSendError: '',
            reactionError: '',

            messageContent: '',
            selectedFiles: [],
            liveMessages: [],
            socket: null,
            replyingTo: null,

            reconnectAttempts: 0,
            maxReconnectAttempts: 8,
            reconnectTimer: null,
            pollingTimer: null,
            terminalClose: false,
            lastMessageId: config.initialLastMessageId ? String(config.initialLastMessageId) : null,
            seenMessageIds: new Set((config.initialMessageIds || []).map(String)),
            pendingAckTimers: {},
            reactionSnapshots: {},
            _visibilityBound: false,
            _ackedDeliveredIds: new Set(),
            _ackedSeenIds: new Set(),
            editingMessageId: null,
            editingContent: '',
            editError: '',
            deleteConfirmMessageId: null,

            connectionLabel() {
                if (this.connectionState === 'live') return 'Live';
                if (this.connectionState === 'polling') return 'Polling';
                if (this.connectionState === 'reconnecting') return 'Reconnecting...';
                if (this.connectionState === 'offline') return 'Offline';
                return 'Connecting...';
            },

            connectionBadgeClass() {
                if (this.connectionState === 'live') {
                    return 'bg-emerald-50 dark:bg-emerald-950/40 text-emerald-600 dark:text-emerald-400 border-emerald-200 dark:border-emerald-800';
                }
                if (this.connectionState === 'polling') {
                    return 'bg-amber-50 dark:bg-amber-950/40 text-amber-600 dark:text-amber-400 border-amber-200 dark:border-amber-800';
                }
                if (this.connectionState === 'offline') {
                    return 'bg-rose-50 dark:bg-rose-950/40 text-rose-600 dark:text-rose-400 border-rose-200 dark:border-rose-800';
                }
                return 'bg-blue-50 dark:bg-blue-950/40 text-blue-600 dark:text-blue-400 border-blue-200 dark:border-blue-800';
            },

            connectionDotClass() {
                if (this.connectionState === 'live') return 'bg-emerald-500 animate-pulse';
                if (this.connectionState === 'polling') return 'bg-amber-500 animate-pulse';
                if (this.connectionState === 'offline') return 'bg-rose-500';
                return 'bg-blue-500 animate-pulse';
            },

            generateClientMsgId() {
                if (window.crypto && typeof window.crypto.randomUUID === 'function') {
                    return 'cm-' + window.crypto.randomUUID();
                }
                return 'cm-' + Date.now() + '-' + Math.random().toString(36).slice(2, 10);
            },

            clearAckTimer(clientMsgId) {
                if (!clientMsgId || !this.pendingAckTimers[clientMsgId]) return;
                clearTimeout(this.pendingAckTimers[clientMsgId]);
                delete this.pendingAckTimers[clientMsgId];
            },

            startAckTimer(clientMsgId) {
                this.clearAckTimer(clientMsgId);
                this.pendingAckTimers[clientMsgId] = setTimeout(() => {
                    delete this.pendingAckTimers[clientMsgId];
                    this.markSendingUncertain(
                        clientMsgId,
                        'Delivery unconfirmed. Check the stream before resending.'
                    );
                }, ACK_TIMEOUT_MS);
            },

            markSendingUncertain(clientMsgId, reason) {
                const idx = this.liveMessages.findIndex(
                    lm => lm.client_msg_id === clientMsgId && lm.send_status === 'sending'
                );
                if (idx === -1) return;
                this.liveMessages[idx] = {
                    ...this.liveMessages[idx],
                    send_status: 'uncertain',
                    is_optimistic: false,
                    can_retry: true,
                    error_message: reason || 'Delivery unconfirmed.'
                };
            },

            markAllSendingUncertain() {
                for (let i = 0; i < this.liveMessages.length; i++) {
                    const lm = this.liveMessages[i];
                    if (lm.send_status === 'sending') {
                        this.clearAckTimer(lm.client_msg_id);
                        this.liveMessages[i] = {
                            ...lm,
                            send_status: 'uncertain',
                            is_optimistic: false,
                            can_retry: true,
                            error_message: 'Connection lost before confirmation. Safe retry ready.'
                        };
                    }
                }
            },

            handleSendError(data) {
                const cid = data && data.client_msg_id ? String(data.client_msg_id) : '';
                let idx = cid
                    ? this.liveMessages.findIndex(lm => lm.client_msg_id === cid)
                    : this.liveMessages.findIndex(lm => lm.send_status === 'sending');

                if (cid) {
                    this.clearAckTimer(cid);
                }
                if (idx === -1) {
                    this.httpSendError = (data && data.message) || 'Message failed to send.';
                    return;
                }

                const existing = this.liveMessages[idx];
                if (existing.client_msg_id) {
                    this.clearAckTimer(existing.client_msg_id);
                }
                const confirmedRejected = Boolean(data && data.rejected);
                this.liveMessages[idx] = {
                    ...existing,
                    send_status: confirmedRejected ? 'rejected' : 'uncertain',
                    is_optimistic: false,
                    can_retry: confirmedRejected,
                    error_message: (data && data.message) || (confirmedRejected ? 'Message rejected.' : 'Delivery unconfirmed.')
                };
            },

            reconcileIncomingMessage(m) {
                if (!m || !m.id) return false;
                const msgId = String(m.id);
                const clientId = m.client_msg_id ? String(m.client_msg_id) : '';
                if (clientId) {
                    this.clearAckTimer(clientId);
                }

                const isSelf = String(m.sender_id) === String(config.currentUserId);
                const normalized = {
                    id: msgId,
                    client_msg_id: clientId || null,
                    content: m.content || '',
                    rendered_content: m.rendered_content || '',
                    sender_id: m.sender_id ? String(m.sender_id) : '',
                    sender_name: m.sender_name || '',
                    sender_initial: m.sender_initial || (m.sender_name || '?').slice(0, 1).toUpperCase(),
                    sender_avatar: resolveAvatarUrl(m.sender_avatar || (isSelf ? config.currentUserAvatar : '')),
                    created_at: m.created_at || 'Just now',
                    is_pinned: Boolean(m.is_pinned),
                    edited_at: m.edited_at || null,
                    is_deleted: Boolean(m.is_deleted),
                    receipt_status: m.receipt_status || 'sent',
                    seen_detail: m.seen_detail || (isSelf ? 'Sent' : ''),
                    attachments: Array.isArray(m.attachments) ? m.attachments : [],
                    reactions: Array.isArray(m.reactions) ? m.reactions : [],
                    call_meta: m.call_meta || null,
                    send_status: 'sent',
                    is_optimistic: false,
                    can_retry: false,
                    error_message: '',
                    is_self: isSelf
                };

                const optIdx = clientId
                    ? this.liveMessages.findIndex(lm => lm.client_msg_id && lm.client_msg_id === clientId)
                    : this.liveMessages.findIndex(
                        lm => isSelf
                            && (lm.send_status === 'sending' || lm.send_status === 'uncertain')
                            && lm.is_self
                            && lm.content === normalized.content
                    );

                const alreadySeen = this.seenMessageIds.has(msgId) || Boolean(document.getElementById('msg-' + msgId));

                if (optIdx !== -1) {
                    const matchedOpt = this.liveMessages[optIdx];
                    if (matchedOpt && matchedOpt.client_msg_id) {
                        this.clearAckTimer(matchedOpt.client_msg_id);
                    }
                    if (alreadySeen) {
                        this.liveMessages.splice(optIdx, 1);
                    } else {
                        this.liveMessages[optIdx] = {
                            ...normalized,
                            client_msg_id: normalized.client_msg_id || (matchedOpt ? matchedOpt.client_msg_id : null)
                        };
                        this.seenMessageIds.add(msgId);
                        this.lastMessageId = msgId;
                        this.updateDmSidebarPreview(normalized);
                    }
                    this.scrollToBottom();
                    return true;
                }

                if (alreadySeen) {
                    this.lastMessageId = msgId;
                    return false;
                }

                this.liveMessages.push(normalized);
                this.seenMessageIds.add(msgId);
                this.lastMessageId = msgId;
                this.updateDmSidebarPreview(normalized);
                this.scrollToBottom();

                if (!isSelf && !normalized.is_deleted) {
                    this.ackReceipts([msgId], document.visibilityState === 'visible' ? 'seen' : 'delivered');
                }
                return true;
            },

            updateDmSidebarPreview(msg) {
                if (isChannel || !config.otherUserId || !msg) return;
                const row = document.querySelector(`[data-dm-user-id="${config.otherUserId}"]`);
                if (!row) return;
                const previewEl = row.querySelector('[data-dm-preview]');
                if (previewEl) {
                    previewEl.textContent = msg.is_deleted
                        ? 'Message deleted'
                        : formatSidebarPreview(msg.content, msg.attachments);
                }
                const timeEl = row.querySelector('[data-dm-time]');
                if (timeEl && msg.created_at) {
                    timeEl.textContent = msg.created_at.replace(/^0(\d:)/, '$1');
                }
            },

            initStream() {
                if (!this._visibilityBound) {
                    this._visibilityBound = true;
                    document.addEventListener('visibilitychange', () => {
                        if (document.visibilityState === 'hidden') {
                            this.stopPolling();
                            return;
                        }
                        if (this.terminalClose) return;
                        this.fetchMissedMessages();
                        this.ackVisiblePeerMessages(false);
                        if (this.wsConnected) {
                            this.startAutoSync();
                        } else {
                            this.startPolling();
                            if (!this.socket || this.socket.readyState === WebSocket.CLOSED) {
                                if (this.reconnectAttempts >= this.maxReconnectAttempts) {
                                    this.reconnectAttempts = 0;
                                }
                                this.connectWebSocket();
                            }
                        }
                    });
                    window.addEventListener('pagehide', () => this.stopPolling());
                }

                this.connectWebSocket();
                this.startAutoSync();
                this.ackVisiblePeerMessages(document.visibilityState !== 'visible');
                this.scrollToBottom();
                window.addEventListener('load', () => this.scrollToBottom());
            },

            connectWebSocket() {
                if (this.terminalClose) return;
                if (this.socket && (this.socket.readyState === WebSocket.OPEN || this.socket.readyState === WebSocket.CONNECTING)) {
                    return;
                }
                if (this.reconnectTimer) {
                    clearTimeout(this.reconnectTimer);
                    this.reconnectTimer = null;
                }

                const protocol = window.location.protocol === 'https:' ? 'wss:' : 'ws:';
                const wsPath = isChannel
                    ? `/ws/chat/c/${config.channelId}/`
                    : `/ws/chat/dm/${config.conversationId}/`;
                const wsUrl = `${protocol}//${window.location.host}${wsPath}`;

                this.connectionState = this.reconnectAttempts > 0 ? 'reconnecting' : 'connecting';

                try {
                    const sock = new WebSocket(wsUrl);
                    this.socket = sock;

                    sock.onopen = () => {
                        if (this.socket !== sock) return;
                        this.wsConnected = true;
                        this.pollingActive = false;
                        this.connectionState = 'live';
                        this.reconnectAttempts = 0;
                        this.startAutoSync();
                        this.fetchMissedMessages();
                    };

                    sock.onmessage = (event) => {
                        if (this.socket !== sock) return;
                        try {
                            const data = JSON.parse(event.data);
                            if (data.event === 'new_message' && data.message) {
                                this.reconcileIncomingMessage(data.message);
                            } else if (data.event === 'message_edited' && data.message) {
                                this.applyMessageEdited(data.message);
                            } else if (data.event === 'message_deleted' && data.data) {
                                this.applyMessageDeleted(data.data);
                            } else if (data.event === 'receipt_updated' && data.data) {
                                this.applyReceiptUpdate(data.data);
                            } else if (data.event === 'incoming_call' && data.call) {
                                window.dispatchEvent(new CustomEvent('aetherspace:incoming_call', { detail: data.call }));
                            } else if (data.event === 'reaction_updated' && data.data) {
                                this.applyServerReactionUpdate(data.data);
                            } else if (data.type === 'error') {
                                if (data.code === 'reaction_rejected') {
                                    this.revertReactionSnapshot(data.message_id, data.emoji, data.message);
                                } else if (data.code === 'edit_rejected') {
                                    this.editError = data.message || 'Unable to edit message.';
                                } else if (data.code === 'delete_rejected') {
                                    this.httpSendError = data.message || 'Unable to delete message.';
                                } else {
                                    this.handleSendError(data);
                                }
                            } else if (data.type === 'chat_message') {
                                this.reconcileIncomingMessage({
                                    id: data.id || data.message_id || ('legacy-' + Date.now()),
                                    content: data.content,
                                    rendered_content: data.rendered_content,
                                    sender_id: data.sender_id,
                                    sender_name: data.sender_name,
                                    sender_initial: data.sender_initial,
                                    created_at: data.created_at,
                                    attachments: data.attachments || [],
                                    reactions: data.reactions || []
                                });
                            }
                        } catch (err) {
                            console.error('Error handling incoming chat event:', err);
                        }
                    };

                    sock.onclose = (event) => {
                        if (this.socket !== sock) return;
                        this.wsConnected = false;
                        this.socket = null;
                        this.markAllSendingUncertain();

                        if (event && TERMINAL_WS_CODES.has(event.code)) {
                            this.terminalClose = true;
                            this.stopPolling();
                            this.connectionState = 'offline';
                            return;
                        }

                        if (document.visibilityState === 'visible') {
                            this.startPolling();
                        } else {
                            this.stopPolling();
                        }

                        if (this.reconnectAttempts < this.maxReconnectAttempts) {
                            const baseDelay = Math.min(30000, 1500 * Math.pow(2, this.reconnectAttempts));
                            const jitter = Math.floor(Math.random() * 500);
                            this.reconnectAttempts++;
                            if (!this.pollingActive) {
                                this.connectionState = 'reconnecting';
                            }
                            this.reconnectTimer = setTimeout(() => {
                                this.reconnectTimer = null;
                                this.connectWebSocket();
                            }, baseDelay + jitter);
                        } else if (!this.pollingActive) {
                            this.connectionState = 'offline';
                        }
                    };

                    sock.onerror = () => {
                        if (this.socket !== sock) return;
                        this.wsConnected = false;
                    };
                } catch (err) {
                    this.wsConnected = false;
                    if (document.visibilityState === 'visible') {
                        this.startPolling();
                    } else {
                        this.connectionState = 'offline';
                    }
                }
            },

            async fetchMissedMessages() {
                if (this.isFetchingMissed || !config.messagesEndpoint) return;
                this.isFetchingMissed = true;
                try {
                    let page = 0;
                    let keepFetching = true;
                    while (keepFetching && page < 10) {
                        page++;
                        const prevCursor = this.lastMessageId;
                        const url = prevCursor
                            ? `${config.messagesEndpoint}?since=${encodeURIComponent(prevCursor)}`
                            : config.messagesEndpoint;

                        const res = await fetch(url, {
                            credentials: 'same-origin',
                            headers: { 'Accept': 'application/json' }
                        });
                        if (res.status === 401 || res.status === 403) {
                            this.terminalClose = true;
                            this.stopPolling();
                            this.connectionState = 'offline';
                            break;
                        }
                        if (!res.ok) break;

                        const data = await res.json();
                        if (!data || data.status !== 'ok') {
                            break;
                        }
                        if (Array.isArray(data.deleted_ids)) {
                            for (const delId of data.deleted_ids) {
                                const liveMatch = this.liveMessages.find(lm => String(lm.id) === String(delId));
                                const ssrWrap = document.querySelector(`[data-msg-content-wrap="${delId}"]:not([data-deleted-placeholder])`);
                                const ssrAtts = document.querySelector(`[data-msg-attachments="${delId}"]`);
                                if ((liveMatch && !liveMatch.is_deleted) || ssrWrap || ssrAtts) {
                                    this.applyMessageDeleted({ message_id: delId, is_deleted: true });
                                }
                            }
                        }
                        if (!Array.isArray(data.messages) || data.messages.length === 0) {
                            break;
                        }

                        for (const msg of data.messages) {
                            this.reconcileIncomingMessage(msg);
                        }

                        if (!data.has_more || !this.lastMessageId || this.lastMessageId === prevCursor) {
                            keepFetching = false;
                        }
                    }
                } catch (err) {
                    console.warn('Missed-message catchup failed:', err);
                } finally {
                    this.isFetchingMissed = false;
                }
            },

            ensureSyncTimer() {
                if (this.terminalClose || document.visibilityState === 'hidden') return;
                if (this.pollingTimer) return;

                this.pollingTimer = setInterval(() => {
                    if (this.terminalClose || document.visibilityState === 'hidden') {
                        this.stopPolling();
                        return;
                    }
                    if (!this.wsConnected && !this.pollingActive) {
                        this.pollingActive = true;
                        this.connectionState = 'polling';
                    }
                    this.fetchMissedMessages();
                }, POLL_INTERVAL_MS);
            },

            startAutoSync() {
                if (this.terminalClose || document.visibilityState === 'hidden') return;
                if (this.wsConnected) {
                    this.pollingActive = false;
                    this.connectionState = 'live';
                }
                this.ensureSyncTimer();
            },

            startPolling() {
                if (this.wsConnected || this.terminalClose || document.visibilityState === 'hidden') return;
                this.pollingActive = true;
                this.connectionState = 'polling';
                this.fetchMissedMessages();
                this.ensureSyncTimer();
            },

            stopPolling() {
                if (this.pollingTimer) {
                    clearInterval(this.pollingTimer);
                    this.pollingTimer = null;
                }
                this.pollingActive = false;
                if (this.wsConnected) {
                    this.connectionState = 'live';
                }
            },

            async submitViaHttpAjax(form, text, clientMsgId) {
                if (!form) return { ok: false, rejected: false, error: 'Message form unavailable.' };
                const formData = new FormData(form);
                formData.set('content', text);
                formData.set('client_msg_id', clientMsgId);

                this.isHttpSending = true;
                this.httpSendError = '';
                try {
                    const res = await fetch(form.action, {
                        method: 'POST',
                        credentials: 'same-origin',
                        headers: {
                            'X-Requested-With': 'XMLHttpRequest',
                            'Accept': 'application/json'
                        },
                        body: formData
                    });
                    const data = await res.json().catch(() => ({}));
                    if (res.ok && data.status === 'ok' && data.message) {
                        this.reconcileIncomingMessage(data.message);
                        return { ok: true, message: data.message };
                    }
                    const isRejected = res.status >= 400 && res.status < 500;
                    const errMsg = data.message || 'Failed to send message.';
                    return { ok: false, rejected: isRejected, error: errMsg };
                } catch (err) {
                    return { ok: false, rejected: false, error: 'Network error sending message. Check stream before resending.' };
                } finally {
                    this.isHttpSending = false;
                }
            },

            async handleSendMessage(e) {
                let text = '';
                const editor = this.$refs.chatEditor;
                if (editor && window.AetherChatComposer) {
                    text = window.AetherChatComposer.domToMarkdown(editor).trim();
                } else {
                    text = (this.messageContent || '').trim();
                }
                const hasFiles = this.selectedFiles.length > 0;
                if (!text && !hasFiles) return;

                if (this.replyingTo && text) {
                    text = `> Replying to @${this.replyingTo.author}: "${this.replyingTo.snippet.replace(/\n/g, ' ')}"\n\n` + text;
                    this.replyingTo = null;
                }

                this.httpSendError = '';
                const clientMsgId = this.generateClientMsgId();
                const form = (e && e.target)
                    ? (e.target.closest('form') || this.$refs.messageForm || document.querySelector('#chatMessageForm'))
                    : (this.$refs.messageForm || document.querySelector('#chatMessageForm'));
                const socketReady = this.socket && this.socket.readyState === WebSocket.OPEN;

                // Use AJAX multipart/HTTP fallback when files attached or WS is not ready
                if (hasFiles || !this.wsConnected || !socketReady) {
                    const result = await this.submitViaHttpAjax(form, text, clientMsgId);
                    if (result.ok) {
                        if (typeof this.clearComposer === 'function') {
                            this.clearComposer();
                        } else {
                            this.messageContent = '';
                        }
                        this.selectedFiles = [];
                        if (this.$refs.fileInput) {
                            this.$refs.fileInput.value = '';
                        }
                    } else {
                        this.httpSendError = result.error;
                    }
                    return;
                }

                // Optimistic WebSocket message with explicit correlation ID & ACK timeout
                const now = new Date();
                const timeStr = now.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });

                this.liveMessages.push({
                    id: clientMsgId,
                    client_msg_id: clientMsgId,
                    content: text,
                    rendered_content: typeof this.formatMessageContent === 'function' ? this.formatMessageContent(text) : text,
                    sender_id: String(config.currentUserId),
                    sender_name: config.currentUserName,
                    sender_initial: config.currentUserInitial,
                    sender_avatar: this.currentUserAvatar,
                    created_at: timeStr,
                    is_pinned: false,
                    attachments: [],
                    reactions: [],
                    send_status: 'sending',
                    is_optimistic: true,
                    can_retry: false,
                    error_message: '',
                    is_self: true
                });

                if (typeof this.clearComposer === 'function') {
                    this.clearComposer();
                } else {
                    this.messageContent = '';
                }
                this.scrollToBottom();
                this.startAckTimer(clientMsgId);

                try {
                    this.socket.send(JSON.stringify({
                        type: 'chat_message',
                        content: text,
                        client_msg_id: clientMsgId
                    }));
                } catch (err) {
                    // Nothing left client before send error: mark rejected safely for retry or HTTP send
                    this.clearAckTimer(clientMsgId);
                    this.handleSendError({
                        client_msg_id: clientMsgId,
                        rejected: true,
                        message: 'WebSocket send failed before transmission.'
                    });
                }
            },

            async retryMessage(item) {
                if (!item || !item.can_retry || (item.send_status !== 'rejected' && item.send_status !== 'uncertain')) return;
                // Reuse the same client_msg_id for uncertain mid-flight sends so server idempotency prevents duplicates
                const retryCid = (item.send_status === 'uncertain' && item.client_msg_id)
                    ? item.client_msg_id
                    : this.generateClientMsgId();
                const idx = this.liveMessages.findIndex(lm => lm.id === item.id);
                if (idx === -1) return;

                const text = item.content;
                const socketReady = this.wsConnected && this.socket && this.socket.readyState === WebSocket.OPEN;

                if (socketReady) {
                    this.liveMessages[idx] = {
                        ...this.liveMessages[idx],
                        id: retryCid,
                        client_msg_id: retryCid,
                        send_status: 'sending',
                        is_optimistic: true,
                        can_retry: false,
                        error_message: ''
                    };
                    this.startAckTimer(retryCid);
                    try {
                        this.socket.send(JSON.stringify({
                            type: 'chat_message',
                            content: text,
                            client_msg_id: retryCid
                        }));
                    } catch (err) {
                        this.clearAckTimer(retryCid);
                        this.handleSendError({
                            client_msg_id: retryCid,
                            rejected: true,
                            message: 'WebSocket send failed.'
                        });
                    }
                    return;
                }

                const form = this.$refs.messageForm || document.querySelector('#chatMessageForm');
                this.liveMessages[idx] = {
                    ...this.liveMessages[idx],
                    client_msg_id: retryCid,
                    send_status: 'sending',
                    is_optimistic: true,
                    can_retry: false,
                    error_message: ''
                };
                const res = await this.submitViaHttpAjax(form, text, retryCid);
                if (!res.ok) {
                    this.handleSendError({
                        client_msg_id: retryCid,
                        rejected: res.rejected,
                        message: res.error
                    });
                }
            },

            ackVisiblePeerMessages(deliveredOnly) {
                const wantSeen = !deliveredOnly && document.visibilityState === 'visible';
                const kind = wantSeen ? 'seen' : 'delivered';
                const idsToAck = [];

                document.querySelectorAll('[data-peer-msg-id]').forEach(el => {
                    const id = el.getAttribute('data-peer-msg-id');
                    if (!id) return;
                    if (wantSeen ? !this._ackedSeenIds.has(id) : !this._ackedDeliveredIds.has(id)) {
                        idsToAck.push(id);
                    }
                });
                for (const lm of this.liveMessages) {
                    if (!lm.is_self && !lm.is_deleted && lm.id && !String(lm.id).startsWith('cm-')) {
                        const id = String(lm.id);
                        if ((wantSeen ? !this._ackedSeenIds.has(id) : !this._ackedDeliveredIds.has(id)) && !idsToAck.includes(id)) {
                            idsToAck.push(id);
                        }
                    }
                }
                if (idsToAck.length > 0) {
                    this.ackReceipts(idsToAck, kind);
                }
            },

            async ackReceipts(messageIds, kind) {
                if (!Array.isArray(messageIds) || messageIds.length === 0) return;
                const cleanIds = messageIds.map(String).filter(id => id && !id.startsWith('cm-'));
                if (cleanIds.length === 0) return;

                cleanIds.forEach(id => {
                    this._ackedDeliveredIds.add(id);
                    if (kind === 'seen') this._ackedSeenIds.add(id);
                });

                if (this.wsConnected && this.socket && this.socket.readyState === WebSocket.OPEN) {
                    try {
                        this.socket.send(JSON.stringify({
                            type: 'ack_receipt',
                            message_ids: cleanIds,
                            kind: kind
                        }));
                        return;
                    } catch (e) {}
                }

                const csrfEl = document.querySelector('[name=csrfmiddlewaretoken]');
                const csrf = csrfEl ? csrfEl.value : '';
                try {
                    const res = await fetch(`/chat/w/${config.workspaceSlug}/api/receipts/`, {
                        method: 'POST',
                        credentials: 'same-origin',
                        headers: {
                            'Content-Type': 'application/json',
                            'X-CSRFToken': csrf
                        },
                        body: JSON.stringify({
                            message_ids: cleanIds,
                            kind: kind,
                            channel_id: isChannel ? config.channelId : null,
                            conversation_id: isChannel ? null : config.conversationId
                        })
                    });
                    if (res.ok) {
                        const data = await res.json().catch(() => ({}));
                        if (Array.isArray(data.updates)) {
                            data.updates.forEach(u => this.applyReceiptUpdate(u));
                        }
                    }
                } catch (err) {}
            },

            receiptTickHtml(status, detail) {
                const title = detail ? detail.replace(/"/g, '&quot;') : '';
                if (status === 'seen') {
                    return `<span class="inline-flex items-center text-blue-500 font-bold" title="${title}" aria-label="Seen">&#10003;&#10003;</span>`;
                }
                if (status === 'delivered') {
                    return `<span class="inline-flex items-center text-slate-400 dark:text-zinc-400 font-bold" title="${title}" aria-label="Delivered">&#10003;&#10003;</span>`;
                }
                return `<span class="inline-flex items-center text-slate-400 dark:text-zinc-500" title="Sent" aria-label="Sent">&#10003;</span>`;
            },

            applyReceiptUpdate(data) {
                if (!data || !data.message_id) return;
                const msgId = String(data.message_id);
                const idx = this.liveMessages.findIndex(lm => String(lm.id) === msgId);
                if (idx !== -1) {
                    this.liveMessages[idx] = {
                        ...this.liveMessages[idx],
                        receipt_status: data.receipt_status || 'sent',
                        seen_detail: data.seen_detail || ''
                    };
                }
                const ssrEl = document.querySelector(`[data-receipt-for="${msgId}"]`);
                if (ssrEl) {
                    ssrEl.innerHTML = this.receiptTickHtml(data.receipt_status || 'sent', data.seen_detail || '');
                }
            },

            startEditMessage(msgId, initialText) {
                const id = String(msgId);
                let text = initialText;
                if (text === undefined || text === null) {
                    const liveItem = this.liveMessages.find(lm => String(lm.id) === id);
                    if (liveItem) {
                        text = liveItem.content || '';
                    } else {
                        const rawEl = document.querySelector(`[data-msg-raw="${id}"]`);
                        text = rawEl ? rawEl.getAttribute('data-msg-raw') || '' : '';
                    }
                }
                this.editingMessageId = id;
                this.editingContent = text || '';
                this.editError = '';
            },

            cancelEditMessage() {
                this.editingMessageId = null;
                this.editingContent = '';
                this.editError = '';
            },

            async saveEditMessage(msgId) {
                const id = String(msgId || this.editingMessageId || '');
                const text = (this.editingContent || '').trim();
                if (!text) {
                    this.editError = 'Message content cannot be empty.';
                    return;
                }
                this.editError = '';

                if (this.wsConnected && this.socket && this.socket.readyState === WebSocket.OPEN) {
                    this.socket.send(JSON.stringify({
                        type: 'edit_message',
                        message_id: id,
                        content: text
                    }));
                    this.cancelEditMessage();
                    return;
                }

                const csrfEl = document.querySelector('[name=csrfmiddlewaretoken]');
                const csrf = csrfEl ? csrfEl.value : '';
                try {
                    const res = await fetch(`/chat/w/${config.workspaceSlug}/api/messages/${id}/edit/`, {
                        method: 'POST',
                        credentials: 'same-origin',
                        headers: {
                            'Content-Type': 'application/json',
                            'X-CSRFToken': csrf
                        },
                        body: JSON.stringify({ content: text })
                    });
                    const data = await res.json().catch(() => ({}));
                    if (res.ok && data.status === 'ok' && data.message) {
                        this.applyMessageEdited(data.message);
                        this.cancelEditMessage();
                    } else {
                        this.editError = data.message || 'Unable to edit message.';
                    }
                } catch (err) {
                    this.editError = 'Network error saving edit.';
                }
            },

            openDeleteModal(msgId) {
                this.deleteConfirmMessageId = String(msgId);
            },

            closeDeleteModal() {
                this.deleteConfirmMessageId = null;
            },

            async confirmDeleteMessage() {
                const id = this.deleteConfirmMessageId;
                if (!id) return;

                if (this.wsConnected && this.socket && this.socket.readyState === WebSocket.OPEN) {
                    this.socket.send(JSON.stringify({
                        type: 'delete_message',
                        message_id: id
                    }));
                    this.closeDeleteModal();
                    return;
                }

                const csrfEl = document.querySelector('[name=csrfmiddlewaretoken]');
                const csrf = csrfEl ? csrfEl.value : '';
                try {
                    const res = await fetch(`/chat/w/${config.workspaceSlug}/api/messages/${id}/delete/`, {
                        method: 'POST',
                        credentials: 'same-origin',
                        headers: { 'X-CSRFToken': csrf }
                    });
                    const data = await res.json().catch(() => ({}));
                    if (res.ok && data.status === 'ok') {
                        this.applyMessageDeleted({ message_id: id, is_deleted: true });
                    } else {
                        this.httpSendError = data.message || 'Unable to delete message.';
                    }
                } catch (err) {
                    this.httpSendError = 'Network error deleting message.';
                } finally {
                    this.closeDeleteModal();
                }
            },

            applyMessageEdited(m) {
                if (!m || !m.id) return;
                const id = String(m.id);
                const idx = this.liveMessages.findIndex(lm => String(lm.id) === id);
                if (idx !== -1) {
                    this.liveMessages[idx] = {
                        ...this.liveMessages[idx],
                        content: m.content || '',
                        rendered_content: m.rendered_content || '',
                        call_meta: m.call_meta !== undefined ? m.call_meta : this.liveMessages[idx].call_meta,
                        edited_at: m.edited_at || (m.call_meta ? this.liveMessages[idx].edited_at : 'Just now')
                    };
                }
                const ssrCallCard = document.querySelector(`[data-call-invite-msg="${id}"]`);
                if (ssrCallCard && m.call_meta && !m.call_meta.is_live) {
                    const statusEl = ssrCallCard.querySelector('[data-call-invite-status]');
                    if (statusEl) {
                        const dur = m.call_meta.duration_display ? ` \u2022 ${m.call_meta.duration_display}` : '';
                        statusEl.textContent = `${m.call_meta.code} \u2022 ${m.call_meta.outcome_label || 'Call ended'}${dur}`;
                        statusEl.className = 'text-[11px] font-mono text-slate-400 dark:text-zinc-500';
                    }
                    const joinBtn = ssrCallCard.querySelector('[data-call-invite-join]');
                    if (joinBtn) {
                        const badge = document.createElement('span');
                        badge.className = 'px-2.5 py-1 text-[11px] font-semibold rounded-lg bg-slate-200/80 dark:bg-zinc-800 text-slate-600 dark:text-zinc-400';
                        badge.textContent = m.call_meta.outcome_label || 'Ended';
                        joinBtn.replaceWith(badge);
                    }
                }
                const ssrBody = document.querySelector(`[data-msg-body="${id}"]`);
                if (ssrBody) {
                    const nextHtml = m.rendered_content || (typeof this.formatMessageContent === 'function' ? this.formatMessageContent(m.content || '') : '');
                    ssrBody.replaceChildren(sanitizeChatHtmlFragment(nextHtml));
                }
                const rawEl = document.querySelector(`[data-msg-raw="${id}"]`);
                if (rawEl) rawEl.setAttribute('data-msg-raw', m.content || '');
                const editedBadge = document.querySelector(`[data-msg-edited="${id}"]`);
                if (editedBadge && m.edited_at) {
                    editedBadge.classList.remove('hidden');
                    editedBadge.textContent = '(edited)';
                }
                if (String(this.lastMessageId) === id) {
                    this.updateDmSidebarPreview(m);
                }
            },

            applyMessageDeleted(data) {
                const id = String((data && (data.message_id || data.id)) || '');
                if (!id) return;
                const idx = this.liveMessages.findIndex(lm => String(lm.id) === id);
                if (idx !== -1) {
                    this.liveMessages[idx] = {
                        ...this.liveMessages[idx],
                        content: '',
                        rendered_content: '',
                        attachments: [],
                        reactions: [],
                        is_pinned: false,
                        is_deleted: true
                    };
                }
                const ssrWrapper = document.querySelector(`[data-msg-content-wrap="${id}"]`);
                if (ssrWrapper && !ssrWrapper.hasAttribute('data-deleted-placeholder')) {
                    const who = (data && data.sender_name) ? String(data.sender_name) : 'sender';
                    const isSelfRow = ssrWrapper.getAttribute('data-is-self') === 'true';
                    ssrWrapper.setAttribute('data-deleted-placeholder', 'true');
                    const deletedNotice = document.createElement('div');
                    deletedNotice.className = 'px-3 py-1.5 rounded-xl border border-dashed border-slate-300 dark:border-zinc-700 bg-slate-100/60 dark:bg-zinc-900/50 text-xs italic text-slate-500 dark:text-zinc-400';
                    deletedNotice.textContent = `Message deleted by ${isSelfRow ? 'you' : who}`;
                    ssrWrapper.replaceChildren(deletedNotice);
                }
                document.querySelectorAll(`[data-msg-attachments="${id}"]`).forEach(el => el.remove());
                const actionsEl = document.querySelector(`[data-msg-actions="${id}"]`);
                if (actionsEl) actionsEl.remove();
                const reactionsEl = document.getElementById('reactions-' + id);
                if (reactionsEl) reactionsEl.remove();
                if (String(this.lastMessageId) === id) {
                    this.updateDmSidebarPreview({ is_deleted: true, content: '', attachments: [] });
                }
            },

            dismissFailedMessage(itemId) {
                const idx = this.liveMessages.findIndex(lm => lm.id === itemId);
                if (idx !== -1) {
                    const item = this.liveMessages[idx];
                    if (item.client_msg_id) this.clearAckTimer(item.client_msg_id);
                    this.liveMessages.splice(idx, 1);
                }
            },

            renderInitialReactions(container, item) {
                if (!container || !item || !Array.isArray(item.reactions) || item.reactions.length === 0) return;
                for (const r of item.reactions) {
                    if (!r || !r.emoji || !(r.count > 0)) continue;
                    const btnId = `reaction-btn-${item.id}-${r.emoji}`;
                    if (document.getElementById(btnId)) continue;
                    const btn = document.createElement('button');
                    btn.type = 'button';
                    btn.id = btnId;
                    const isActive = Array.isArray(r.user_ids) && r.user_ids.includes(String(config.currentUserId));
                    btn.className = isActive
                        ? 'inline-flex items-center space-x-1 px-2.5 py-0.5 rounded-full text-xs transition-all active:scale-95 bg-blue-50/90 dark:bg-blue-950/60 border border-blue-400 dark:border-blue-600 text-blue-700 dark:text-blue-300 font-semibold ring-1 ring-blue-400/30'
                        : 'inline-flex items-center space-x-1 px-2.5 py-0.5 rounded-full text-xs transition-all active:scale-95 bg-slate-100 dark:bg-zinc-800 hover:bg-slate-200 dark:hover:bg-zinc-700 border border-slate-200 dark:border-zinc-700 text-slate-700 dark:text-zinc-300';
                    const emojiSpan = document.createElement('span');
                    emojiSpan.textContent = r.emoji;
                    btn.replaceChildren(emojiSpan);
                    if (r.count > 1) {
                        const countSpan = document.createElement('span');
                        countSpan.className = 'text-[10px] font-bold ml-1';
                        countSpan.textContent = String(r.count);
                        btn.appendChild(countSpan);
                    }
                    btn.onclick = () => this.toggleReaction(item.id, r.emoji);
                    container.appendChild(btn);
                }
            },

            saveReactionSnapshot(messageId, emoji) {
                const key = `${messageId}:${emoji}`;
                const btnId = `reaction-btn-${messageId}-${emoji}`;
                const existingBtn = document.getElementById(btnId);
                this.reactionSnapshots[key] = existingBtn ? existingBtn.cloneNode(true) : null;
            },

            revertReactionSnapshot(messageId, emoji, errMsg) {
                if (!messageId || !emoji) return;
                const key = `${messageId}:${emoji}`;
                const container = document.getElementById('reactions-' + messageId);
                const btnId = `reaction-btn-${messageId}-${emoji}`;
                const currentBtn = document.getElementById(btnId);

                if (Object.prototype.hasOwnProperty.call(this.reactionSnapshots, key)) {
                    const snap = this.reactionSnapshots[key];
                    delete this.reactionSnapshots[key];
                    if (currentBtn) currentBtn.remove();
                    if (snap && container) {
                        snap.onclick = () => this.toggleReaction(messageId, emoji);
                        container.appendChild(snap);
                    }
                }
                this.reactionError = errMsg || 'You do not have permission to react to this message.';
                setTimeout(() => { this.reactionError = ''; }, 4000);
            },

            applyServerReactionUpdate(rData) {
                if (!rData || !rData.message_id || !rData.emoji) return;
                const key = `${rData.message_id}:${rData.emoji}`;
                delete this.reactionSnapshots[key];

                const container = document.getElementById('reactions-' + rData.message_id);
                const btnId = `reaction-btn-${rData.message_id}-${rData.emoji}`;
                let btn = document.getElementById(btnId);
                if (!container) return;

                if (rData.total_count === 0 && btn) {
                    btn.remove();
                } else if (rData.total_count > 0) {
                    if (!btn) {
                        btn = document.createElement('button');
                        btn.type = 'button';
                        btn.id = btnId;
                        btn.className = 'inline-flex items-center space-x-1 px-2 py-0.5 rounded-full text-xs bg-blue-50 dark:bg-blue-950/60 border border-blue-200 dark:border-blue-800 text-blue-700 dark:text-blue-300 transition-transform active:scale-95';
                        btn.onclick = () => this.toggleReaction(rData.message_id, rData.emoji);
                        container.appendChild(btn);
                    }
                    const emojiSpan = document.createElement('span');
                    emojiSpan.textContent = rData.emoji;
                    btn.replaceChildren(emojiSpan);
                    if (rData.total_count > 1) {
                        const countSpan = document.createElement('span');
                        countSpan.className = 'text-[10px] font-bold ml-1';
                        countSpan.textContent = String(rData.total_count);
                        btn.appendChild(countSpan);
                    }
                }
            },

            applyOptimisticReactionDom(messageId, emoji) {
                this.saveReactionSnapshot(messageId, emoji);
                const container = document.getElementById('reactions-' + messageId);
                const btnId = `reaction-btn-${messageId}-${emoji}`;
                const existingBtn = document.getElementById(btnId);
                if (existingBtn) {
                    existingBtn.remove();
                } else if (container) {
                    const newBtn = document.createElement('button');
                    newBtn.type = 'button';
                    newBtn.id = btnId;
                    newBtn.className = 'inline-flex items-center space-x-1 px-2 py-0.5 rounded-full text-xs bg-blue-50 dark:bg-blue-950/60 border border-blue-200 dark:border-blue-800 text-blue-700 dark:text-blue-300 transition-transform active:scale-95';
                    const emojiSpan = document.createElement('span');
                    emojiSpan.textContent = emoji;
                    newBtn.replaceChildren(emojiSpan);
                    newBtn.onclick = () => this.toggleReaction(messageId, emoji);
                    container.appendChild(newBtn);
                }
            }
        };
    }

    window.AetherChatStream = {
        createStreamMixin: createStreamMixin
    };
})();
