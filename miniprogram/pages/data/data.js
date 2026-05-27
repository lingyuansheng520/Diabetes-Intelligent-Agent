var API_BASE = 'http://127.0.0.1:8000'
var USER_ID = 'test_user_001'
var SAFE_MIN = 3.9
var SAFE_MAX = 10.0

Page({
  data: {
    summary: {
      average: '--',
      timeInRange: '--'
    },
    dates: [],
    values: [],
    recentRecords: [],
    loading: false,
    emptyText: '暂无最近 7 天血糖记录'
  },

  onShow: function () {
    var self = this
    wx.nextTick(function () {
      self.fetchTrends()
    })
  },

  parseTrendValues: function (rawValues) {
    var values = []
    var i
    var num
    if (!rawValues || !rawValues.length) {
      return values
    }
    for (i = 0; i < rawValues.length; i++) {
      num = Number(rawValues[i])
      if (typeof num === 'number' && !isNaN(num) && isFinite(num)) {
        values.push(num)
      }
    }
    return values
  },

  fetchTrends: function () {
    var self = this
    this.setData({ loading: true })
    wx.request({
      url: API_BASE + '/logs/trends/' + USER_ID,
      method: 'GET',
      timeout: 15000,
      success: function (res) {
        if (!(res.statusCode >= 200 && res.statusCode < 300 && res.data && res.data.ok)) {
          return
        }

        var dates = res.data.dates || []
        var values = self.parseTrendValues(res.data.values || [])
        self.setData({
          dates: dates,
          values: values,
          summary: self.buildSummary(values),
          recentRecords: self.buildRecentRecords(dates, values),
          loading: false
        })
        self.initChart(dates, values)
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
        self.setData({ loading: false })
      }
    })
  },

  buildSummary: function (values) {
    var sum = 0
    var inRangeCount = 0
    var i
    var value
    var average

    if (!values.length) {
      return {
        average: '--',
        timeInRange: '--'
      }
    }

    for (i = 0; i < values.length; i++) {
      value = values[i]
      sum = sum + value
      if (value >= SAFE_MIN && value <= SAFE_MAX) {
        inRangeCount = inRangeCount + 1
      }
    }

    average = sum / values.length
    return {
      average: average.toFixed(1),
      timeInRange: String(Math.round((inRangeCount / values.length) * 100)) + '%'
    }
  },

  buildRecentRecords: function (dates, values) {
    var records = []
    var i
    var record

    for (i = 0; i < dates.length; i++) {
      record = {
        id: dates[i] + '-' + i,
        date: dates[i],
        value: values[i],
        status: this.getStatus(values[i]),
        statusClass: this.getStatusClass(values[i])
      }
      records.push(record)
    }

    records.reverse()
    if (records.length > 6) {
      records = records.slice(0, 6)
    }
    return records
  },

  getStatus: function (value) {
    if (value < SAFE_MIN) {
      return '偏低'
    }
    if (value > SAFE_MAX) {
      return '偏高'
    }
    return '达标'
  },

  getStatusClass: function (value) {
    if (value < SAFE_MIN) {
      return 'low'
    }
    if (value > SAFE_MAX) {
      return 'high'
    }
    return 'normal'
  },

  computeYMax: function (values) {
    var maxVal = 12
    var i
    if (SAFE_MAX > maxVal) {
      maxVal = SAFE_MAX
    }
    for (i = 0; i < values.length; i++) {
      if (values[i] > maxVal) {
        maxVal = values[i]
      }
    }
    return maxVal
  },

  initChart: function (dates, values) {
    var self = this
    var component = this.selectComponent('#glucoseChart')
    if (!component) {
      return
    }

    component.init(function (canvas, width, height, dpr) {
      var chart = self.createLineChart(canvas, width, height, dpr)
      chart.setOption(self.buildChartOption(dates, values))
      return chart
    })
  },

  buildChartOption: function (dates, values) {
    return {
      xAxis: {
        data: dates
      },
      yAxis: {
        min: 0,
        max: this.computeYMax(values)
      },
      series: [
        {
          type: 'line',
          smooth: true,
          data: values,
          lineStyle: {
            color: '#9fd7ff'
          },
          markArea: {
            data: [[{ yAxis: SAFE_MIN }, { yAxis: SAFE_MAX }]]
          }
        }
      ]
    }
  },

  createLineChart: function (canvas, width, height, dpr) {
    var self = this
    var ctx = canvas.getContext('2d')
    ctx.scale(dpr, dpr)
    return {
      setOption: function (option) {
        self.drawChart(ctx, width, height, option)
      }
    }
  },

  buildChartPoints: function (values, dates, padding, chartWidth, chartHeight, yMax) {
    var points = []
    var i
    var x
    var y

    for (i = 0; i < values.length; i++) {
      if (values.length === 1) {
        x = padding.left + chartWidth / 2
      } else {
        x = padding.left + (chartWidth * i) / (values.length - 1)
      }
      y = padding.top + chartHeight - (values[i] / yMax) * chartHeight
      points.push({
        x: x,
        y: y,
        value: values[i],
        date: dates[i]
      })
    }
    return points
  },

  drawChart: function (ctx, width, height, option) {
    var values = option.series[0].data
    var dates = option.xAxis.data
    var padding = { top: 28, right: 22, bottom: 42, left: 42 }
    var chartWidth = width - padding.left - padding.right
    var chartHeight = height - padding.top - padding.bottom
    var yMax = option.yAxis.max
    var points

    ctx.clearRect(0, 0, width, height)
    this.drawSafeRange(ctx, padding, chartWidth, chartHeight, yMax)
    this.drawGrid(ctx, padding, chartWidth, chartHeight)

    if (!values.length) {
      ctx.fillStyle = '#9aa8b4'
      ctx.font = '14px sans-serif'
      ctx.textAlign = 'center'
      ctx.fillText(this.data.emptyText, width / 2, height / 2)
      return
    }

    points = this.buildChartPoints(values, dates, padding, chartWidth, chartHeight, yMax)
    this.drawSmoothLine(ctx, points)
    this.drawPoints(ctx, points)
    this.drawAxisLabels(ctx, padding, chartWidth, chartHeight, yMax, dates)
  },

  drawSafeRange: function (ctx, padding, chartWidth, chartHeight, yMax) {
    var safeTop = padding.top + chartHeight - (SAFE_MAX / yMax) * chartHeight
    var safeBottom = padding.top + chartHeight - (SAFE_MIN / yMax) * chartHeight
    ctx.fillStyle = 'rgba(71, 195, 120, 0.12)'
    ctx.fillRect(padding.left, safeTop, chartWidth, safeBottom - safeTop)
    ctx.fillStyle = '#47c378'
    ctx.font = '11px sans-serif'
    ctx.textAlign = 'left'
    ctx.fillText('Safe Range', padding.left + 8, safeTop + 16)
  },

  drawGrid: function (ctx, padding, chartWidth, chartHeight) {
    var i
    var y
    ctx.strokeStyle = '#edf2f6'
    ctx.lineWidth = 1
    for (i = 0; i <= 4; i++) {
      y = padding.top + (chartHeight * i) / 4
      ctx.beginPath()
      ctx.moveTo(padding.left, y)
      ctx.lineTo(padding.left + chartWidth, y)
      ctx.stroke()
    }
  },

  drawSmoothLine: function (ctx, points) {
    var i
    var previous
    var current
    var cx
    if (!points.length) {
      return
    }
    ctx.strokeStyle = '#9fd7ff'
    ctx.lineWidth = 3
    ctx.lineCap = 'round'
    ctx.lineJoin = 'round'
    ctx.beginPath()
    ctx.moveTo(points[0].x, points[0].y)
    for (i = 1; i < points.length; i++) {
      previous = points[i - 1]
      current = points[i]
      cx = (previous.x + current.x) / 2
      ctx.quadraticCurveTo(previous.x, previous.y, cx, (previous.y + current.y) / 2)
      ctx.quadraticCurveTo(cx, (previous.y + current.y) / 2, current.x, current.y)
    }
    ctx.stroke()
  },

  drawPoints: function (ctx, points) {
    var i
    var point
    for (i = 0; i < points.length; i++) {
      point = points[i]
      ctx.beginPath()
      ctx.arc(point.x, point.y, 4, 0, Math.PI * 2)
      ctx.fillStyle = '#ffffff'
      ctx.fill()
      ctx.strokeStyle = '#2b8fd8'
      ctx.lineWidth = 2
      ctx.stroke()
    }
  },

  drawAxisLabels: function (ctx, padding, chartWidth, chartHeight, yMax, dates) {
    var i
    var value
    var y
    ctx.fillStyle = '#8a98a6'
    ctx.font = '11px sans-serif'
    ctx.textAlign = 'right'
    for (i = 0; i <= 4; i++) {
      value = ((yMax * (4 - i)) / 4).toFixed(0)
      y = padding.top + (chartHeight * i) / 4 + 4
      ctx.fillText(value, padding.left - 8, y)
    }

    if (!dates.length) {
      return
    }

    ctx.textAlign = 'center'
    ctx.fillText(dates[0], padding.left, padding.top + chartHeight + 28)
    if (dates.length > 1) {
      ctx.fillText(dates[dates.length - 1], padding.left + chartWidth, padding.top + chartHeight + 28)
    }
  }
})
