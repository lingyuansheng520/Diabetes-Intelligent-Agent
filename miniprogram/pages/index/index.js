var API_BASE = 'http://127.0.0.1:8000'
var USER_ID = 'test_user_001'

Page({
  data: {
    greeting: '你好，我是糖宝AI',
    greetingDesc: '今天也一起稳稳管理血糖吧',
    glucoseStats: [
      { label: 'Average', value: '--', unit: 'mmol/L' },
      { label: 'High', value: '--', unit: 'mmol/L' },
      { label: 'Low', value: '--', unit: 'mmol/L' }
    ],
    quickQuestion: '',
    apps: [
      { icon: '🍽', title: '饮食分析', url: '/pages/diet/diet' },
      { icon: '📅', title: '每日数据', url: '/pages/data/data', tab: true },
      { icon: '📈', title: '血糖曲线', url: '/pages/data/data', tab: true },
      { icon: '🛡', title: '预防建议', url: '/pages/chat/chat' }
    ],
    glucoseValue: '',
    mealOptions: ['餐前', '餐后'],
    mealIndex: 0
  },

  onLoad: function () {
    // Keep initial render fast; defaults are already in data.
  },

  onShow: function () {
    var self = this
    wx.nextTick(function () {
      self.fetchStats()
    })
  },

  formatStatValue: function (v) {
    if (v == null) {
      return '--'
    }
    return String(v)
  },

  fetchStats: function () {
    var self = this
    wx.request({
      url: API_BASE + '/stats/' + USER_ID,
      method: 'GET',
      timeout: 15000,
      success: function (res) {
        if (!(res.statusCode >= 200 && res.statusCode < 300 && res.data && res.data.ok)) {
          return
        }
        var average = res.data.average
        var max = res.data.max
        var min = res.data.min
        self.setData({
          glucoseStats: [
            { label: 'Average', value: self.formatStatValue(average), unit: 'mmol/L' },
            { label: 'High', value: self.formatStatValue(max), unit: 'mmol/L' },
            { label: 'Low', value: self.formatStatValue(min), unit: 'mmol/L' }
          ]
        })
      },
      fail: function (err) {
        var msg = (err && err.errMsg && err.errMsg.indexOf('timeout') >= 0)
          ? '连接超时，请确认后端已启动'
          : 'API Error'
        wx.showToast({
          title: msg,
          icon: 'none'
        })
      },
      complete: function () {
      }
    })
  },

  goChat: function () {
    wx.navigateTo({
      url: '/pages/chat/chat'
    })
  },

  onQuickQuestionInput: function (e) {
    this.setData({
      quickQuestion: e.detail.value
    })
  },

  submitQuickQuestion: function () {
    var question = this.data.quickQuestion.trim()
    if (!question) {
      wx.showToast({
        title: '请输入问题',
        icon: 'none'
      })
      return
    }

    wx.navigateTo({
      url: '/pages/chat/chat?question=' + encodeURIComponent(question)
    })
  },

  openApp: function (e) {
    var index = e.currentTarget.dataset.index
    var app = this.data.apps[index]
    var url = e.currentTarget.dataset.url
    var isTab = e.currentTarget.dataset.tab
    if (!url && app) {
      url = app.url
    }
    if (!isTab && app) {
      isTab = app.tab
    }
    if (!url) {
      return
    }

    if (isTab) {
      wx.switchTab({
        url: url
      })
      return
    }

    wx.navigateTo({
      url: url
    })
  },

  onGlucoseInput: function (e) {
    this.setData({
      glucoseValue: e.detail.value
    })
  },

  onMealChange: function (e) {
    this.setData({
      mealIndex: Number(e.detail.value)
    })
  },

  isValidNumber: function (value) {
    return typeof value === 'number' && !isNaN(value) && isFinite(value)
  },

  confirmQuickLog: function () {
    var self = this
    var raw = this.data.glucoseValue.trim()
    if (!raw) {
      wx.showToast({
        title: '请输入血糖值',
        icon: 'none'
      })
      return
    }

    var value = Number(raw)
    if (!self.isValidNumber(value) || value <= 0) {
      wx.showToast({
        title: '请输入有效血糖值',
        icon: 'none'
      })
      return
    }

    var category = this.data.mealOptions[this.data.mealIndex]

    wx.request({
      url: API_BASE + '/logs/glucose',
      method: 'POST',
      header: { 'content-type': 'application/json' },
      data: {
        user_id: USER_ID,
        value: value,
        category: category
      },
      success: function (res) {
        if (res.statusCode >= 200 && res.statusCode < 300 && res.data && res.data.ok) {
          wx.showToast({
            title: '记录成功',
            icon: 'success'
          })
          self.setData({
            glucoseValue: ''
          })
          self.fetchStats()
          return
        }
        var err = (res.data && res.data.error) || '记录失败'
        wx.showToast({
          title: err.length > 20 ? '记录失败' : err,
          icon: 'none'
        })
      },
      fail: function () {
        wx.showToast({
          title: 'API Error',
          icon: 'none'
        })
      },
      complete: function () {
      }
    })
  }
})
