Component({
  properties: {
    canvasId: {
      type: String,
      value: 'ec-canvas'
    }
  },

  methods: {
    init(callback) {
      const query = this.createSelectorQuery()
      query
        .select(`#${this.data.canvasId}`)
        .fields({ node: true, size: true })
        .exec((res) => {
          const info = res && res[0]
          if (!info || !info.node) {
            return
          }

          const canvas = info.node
          const dpr = wx.getSystemInfoSync().pixelRatio || 1
          canvas.width = info.width * dpr
          canvas.height = info.height * dpr
          callback(canvas, info.width, info.height, dpr)
        })
    }
  }
})
