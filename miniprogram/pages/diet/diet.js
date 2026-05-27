const API_BASE = 'http://127.0.0.1:8000'
const USER_ID = 'test_user_001'
const INTERRUPT_FLAG = '\n--INTERRUPT--\n'

Page({
  data: {
    imagePath: '',
    uploadedUrl: '',
    analyzing: false,
    resultText: '',
    result: null
  },

  chooseImage() {
    if (this.data.analyzing) {
      return
    }

    wx.chooseImage({
      count: 1,
      sizeType: ['compressed'],
      sourceType: ['album', 'camera'],
      success: (res) => {
        this.setData({
          imagePath: res.tempFilePaths[0],
          uploadedUrl: '',
          resultText: '',
          result: null
        })
      }
    })
  },

  startAnalysis() {
    if (this.data.analyzing) {
      return
    }

    if (!this.data.imagePath) {
      wx.showToast({
        title: '请先上传图片',
        icon: 'none'
      })
      return
    }

    this.setData({
      analyzing: true,
      resultText: '',
      result: null
    })

    if (this.data.uploadedUrl) {
      this.analyzeImage(this.data.uploadedUrl)
      return
    }

    wx.uploadFile({
      url: API_BASE + '/upload',
      filePath: this.data.imagePath,
      name: 'file',
      timeout: 60000,
      success: (res) => {
        let data = {}
        try {
          data = JSON.parse(res.data || '{}')
        } catch (err) {
          data = {}
        }

        if (!data.ok || !data.url) {
          this.handleError(data.error || '图片上传失败')
          return
        }

        const uploadedUrl = API_BASE + data.url
        this.setData({ uploadedUrl })
        this.analyzeImage(uploadedUrl)
      },
      fail: (err) => {
        this.handleError(err.errMsg || '图片上传失败')
      }
    })
  },

  analyzeImage(imageUrl) {
    var self = this
    wx.request({
      url: API_BASE + '/vision/analyze',
      method: 'POST',
      timeout: 90000,
      header: {
        'content-type': 'application/json'
      },
      data: {
        user_id: USER_ID,
        image_url: imageUrl
      },
      success: function (res) {
        if (!(res.statusCode >= 200 && res.statusCode < 300 && res.data && res.data.ok)) {
          self.handleError((res.data && res.data.error) || '分析失败')
          wx.showToast({
            title: 'API Error',
            icon: 'none'
          })
          return
        }
        var summary = res.data.summary || ''
        var visionResult = res.data.vision_result || {}
        self.setData({
          analyzing: false,
          resultText: summary,
          result: self.buildResultFromVision(summary, visionResult)
        })
      },
      fail: function (err) {
        var errMsg = (err && err.errMsg) || '分析失败'
        if (errMsg.indexOf('timeout') >= 0) {
          errMsg = '识图超时，请确认后端已启动后重试'
        }
        self.handleError(errMsg)
        wx.showToast({
          title: errMsg.length > 20 ? '请求失败' : errMsg,
          icon: 'none'
        })
      },
      complete: function () {
        self.setData({ analyzing: false })
      }
    })
  },

  buildResultFromVision(summary, visionResult) {
    var foodName = visionResult.food_name || '图片餐食'
    var calories = visionResult.estimated_calories
    var carbs = visionResult.carbohydrates_g
    return {
      foodName: foodName,
      carbs: carbs != null ? String(carbs) + ' g' : this.matchText(summary, /(碳水化合物|碳水)[^0-9]*(\d+(?:\.\d+)?\s*g?)/i) || '--',
      calories: calories != null ? String(calories) + ' kcal' : this.matchText(summary, /(热量|卡路里|calories?)[^0-9]*(\d+(?:\.\d+)?\s*(?:kcal|千卡)?)/i) || '--'
    }
  },

  stripControlPayload(text) {
    const interruptIndex = text.indexOf(INTERRUPT_FLAG)
    if (interruptIndex >= 0) {
      return text.slice(0, interruptIndex).trim()
    }
    return text.trim()
  },

  parseResult(text) {
    if (!text) {
      return null
    }

    return {
      foodName: this.matchText(text, /(食物名称|食物|主要食物)[:：]\s*([^\n，,]+)/) || '图片餐食',
      carbs: this.matchText(text, /(碳水化合物|碳水)[^0-9]*(\d+(?:\.\d+)?\s*g?)/i) || '--',
      calories: this.matchText(text, /(热量|卡路里|calories?)[^0-9]*(\d+(?:\.\d+)?\s*(?:kcal|千卡)?)/i) || '--'
    }
  },

  matchText(text, pattern) {
    const match = text.match(pattern)
    return match && match[2] ? match[2].trim() : ''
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

  handleError(message) {
    this.setData({ analyzing: false })
    wx.showToast({
      title: message.length > 20 ? '操作失败' : message,
      icon: 'none'
    })
  }
})
