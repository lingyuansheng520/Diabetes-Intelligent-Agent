const API_BASE = 'http://127.0.0.1:8000'
const USER_ID = 'test_user_001'
const INTERRUPT_FLAG = '\n--INTERRUPT--\n'

Page({
  data: {
    userId: USER_ID,
    inputValue: '',
    messages: [],
    sending: false,
    scrollToView: '',
    pendingInterrupt: null,
    confirmVisible: false,
    confirmText: ''
  },

  onLoad(options = {}) {
    if (options.question) {
      this.setData({
        inputValue: decodeURIComponent(options.question)
      })
    }
    this.fetchHistory()
  },

  onInput(e) {
    this.setData({
      inputValue: e.detail.value
    })
  },

  addMessage(role, content, extra = {}) {
    const id = Date.now() + '-' + Math.random().toString(16).slice(2)
    const messages = this.data.messages.concat([{ id, role, content, type: 'text', ...extra }])
    this.setData({
      messages,
      scrollToView: `msg-${id}`
    })
    return messages.length - 1
  },

  setMessages(messages) {
    const last = messages[messages.length - 1]
    this.setData({
      messages,
      scrollToView: last ? `msg-${last.id}` : ''
    })
  },

  updateMessage(index, content) {
    if (index < 0 || !this.data.messages[index]) {
      return
    }
    this.setData({
      [`messages[${index}].content`]: content,
      scrollToView: `msg-${this.data.messages[index].id}`
    })
  },

  fetchHistory() {
    wx.request({
      url: `${API_BASE}/history/${this.data.userId}`,
      method: 'GET',
      success: (res) => {
        const list = res.data && res.data.messages ? res.data.messages : []
        if (!list.length) {
          this.addMessage('agent', '你好，我是你的糖尿病健康助手。你可以记录血糖、查询饮食 GI、查看趋势图，也可以发送饮食图片让我帮你识别。')
          return
        }
        const messages = list.map((item, index) => ({
          id: `history-${index}`,
          role: item.role === 'user' ? 'user' : 'agent',
          content: item.content || '',
          type: 'text'
        }))
        this.setMessages(messages)
      },
      fail: () => {
        this.addMessage('agent', '你好，我是你的糖尿病健康助手。当前未能加载历史记录。')
        wx.showToast({
          title: 'API Error',
          icon: 'none'
        })
      },
      complete: () => {
      }
    })
  },

  sendMsg() {
    const text = this.data.inputValue.trim()
    if (!text || this.data.sending) {
      return
    }

    this.addMessage('user', text)
    this.sendChatRequest(text)
    this.setData({ inputValue: '' })
  },

  sendChatRequest(text, imageUrl = '') {
    const agentIndex = this.addMessage('agent', '')

    this.setData({
      sending: true
    })

    let buffer = ''
    let decoder = null
    if (typeof TextDecoder !== 'undefined') {
      decoder = new TextDecoder('utf-8')
    }

    const task = wx.request({
      url: `${API_BASE}/chat`,
      method: 'POST',
      enableChunked: true,
      header: {
        'content-type': 'application/json'
      },
      data: {
        user_id: this.data.userId,
        message: text,
        image_url: imageUrl
      },
      success: () => {
        this.setData({ sending: false })
      },
      fail: (err) => {
        this.updateMessage(agentIndex, `请求失败：${err.errMsg || '未知错误'}`)
        wx.showToast({
          title: 'API Error',
          icon: 'none'
        })
        this.setData({ sending: false })
      },
      complete: () => {
        this.setData({ sending: false })
      }
    })

    task.onChunkReceived((res) => {
      const chunkText = this.decodeChunk(res.data, decoder)
      buffer += chunkText

      const interruptIndex = buffer.indexOf(INTERRUPT_FLAG)
      if (interruptIndex >= 0) {
        const normalText = buffer.slice(0, interruptIndex)
        const controlText = buffer.slice(interruptIndex + INTERRUPT_FLAG.length)
        this.updateMessage(agentIndex, normalText)
        this.handleInterrupt(controlText)
        return
      }

      this.updateMessage(agentIndex, buffer)
    })
  },

  chooseImage() {
    if (this.data.sending) {
      return
    }
    wx.chooseImage({
      count: 1,
      sizeType: ['compressed'],
      sourceType: ['album', 'camera'],
      success: (res) => {
        const tempPath = res.tempFilePaths[0]
        this.addMessage('user', '', {
          type: 'image',
          imageUrl: tempPath
        })
        this.uploadImage(tempPath)
      }
    })
  },

  uploadImage(filePath) {
    this.setData({ sending: true })
    wx.uploadFile({
      url: `${API_BASE}/upload`,
      filePath,
      name: 'file',
      success: (res) => {
        let data = {}
        try {
          data = JSON.parse(res.data || '{}')
        } catch (err) {
          data = {}
        }
        if (!data.ok || !data.url) {
          this.addMessage('agent', `图片上传失败：${data.error || '服务端未返回图片地址'}`)
          this.setData({ sending: false })
          return
        }
        this.sendChatRequest('请识别这张图片里的食物，并估算热量。', `${API_BASE}${data.url}`)
      },
      fail: (err) => {
        this.addMessage('agent', `图片上传失败：${err.errMsg || '未知错误'}`)
        this.setData({ sending: false })
      }
    })
  },

  decodeChunk(data, decoder) {
    if (typeof data === 'string') {
      return data
    }

    if (decoder && data instanceof ArrayBuffer) {
      return decoder.decode(data, { stream: true })
    }

    if (data instanceof ArrayBuffer) {
      const bytes = new Uint8Array(data)
      return decodeURIComponent(
        Array.prototype.map.call(bytes, (byte) => `%${(`00${byte.toString(16)}`).slice(-2)}`).join('')
      )
    }

    return ''
  },

  handleInterrupt(controlText) {
    try {
      const payload = JSON.parse(controlText)
      if (payload.type === 'interrupt' && payload.proposed_record) {
        this.setData({
          pendingInterrupt: payload,
          confirmVisible: true,
          confirmText: JSON.stringify(payload.proposed_record, null, 2)
        })
      }
    } catch (err) {
      console.warn('Interrupt parse failed:', err, controlText)
    }
  },

  onApproveRecord() {
    this.closeConfirm()
    this.confirmRecord('approve')
  },

  onModifyRecord() {
    this.closeConfirm()
    this.confirmRecord('modify')
  },

  closeConfirm() {
    this.setData({
      confirmVisible: false,
      confirmText: ''
    })
  },

  confirmRecord(action) {
    wx.request({
      url: `${API_BASE}/confirm`,
      method: 'POST',
      header: {
        'content-type': 'application/json'
      },
      data: {
        user_id: this.data.userId,
        action
      },
      success: (res) => {
        if (res.data && res.data.message) {
          this.addMessage('agent', res.data.message)
        }
      },
      fail: (err) => {
        this.addMessage('agent', `确认失败：${err.errMsg || '未知错误'}`)
        wx.showToast({
          title: 'API Error',
          icon: 'none'
        })
      },
      complete: () => {
      }
    })
  }
})
