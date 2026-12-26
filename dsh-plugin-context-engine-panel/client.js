window.__ModuleLoader__.load({
  id: '@local/dsh-plugin-context-engine-panel',
  factory(require) {
    const React = require('react')
    const h = React.createElement
    const { useCallback, useEffect, useRef, useState } = React

    const PKG = '@local/dsh-plugin-context-engine-panel'
    const NS = 'contextEnginePanel'
    const ID = 'context-engine-panel'
    const KIND = 'context-engine'
    const ROUTE = '/api/context-engine/proxy'
    const KNOWN_KINDS = ['doc', 'session', 'skill', 'memory', 'instruction', 'fact']
    const KNOWN_SCOPES = ['personal', 'project', 'global']

    const CSS = `
.CTX_root{font-family:var(--dsw-font-family);font-size:12px;line-height:1.5;color:var(--dsw-alias-label-primary);box-sizing:border-box;-webkit-font-smoothing:antialiased}
.CTX_root *,.CTX_root *::before,.CTX_root *::after{box-sizing:border-box}
.CTX_root button,.CTX_root input,.CTX_root select{font-family:inherit}
.CTX_rootSidebar{flex:1 1 auto;min-height:0;height:100%;overflow-y:auto;overflow-x:hidden;overscroll-behavior:contain;padding:10px 12px 28px;scrollbar-width:thin}
.CTX_pane{flex:1 1 auto;height:100%;min-height:0;overflow:hidden;display:flex;flex-direction:column;background:var(--dsw-alias-bg-base);font:var(--dsw-font-xxs-12);color:var(--dsw-alias-label-primary)}
div:has(> .CTX_pane){display:flex;flex-direction:column;height:100%;min-height:0;overflow:hidden}
.CTX_pane > .CTX_root{flex:1 1 auto;min-height:0;height:auto}
.CTX_rootSettings{padding:8px 0 24px;min-width:0}
.CTX_header{display:flex;align-items:flex-start;justify-content:space-between;gap:12px;flex-wrap:wrap;margin-bottom:12px}
.CTX_compact .CTX_header{gap:8px}
.CTX_headerMain{display:flex;align-items:center;gap:9px;min-width:0}
.CTX_logo{width:30px;height:30px;border-radius:9px;flex:none;display:flex;align-items:center;justify-content:center;background:var(--dsw-alias-bg-layer-2);border:.5px solid var(--dsw-alias-border-l2);color:var(--dsw-alias-brand-primary)}
.CTX_compact .CTX_logo{width:26px;height:26px;border-radius:8px}
.CTX_titles{min-width:0}
.CTX_title{font-size:16px;font-weight:600;line-height:1.25;color:var(--dsw-alias-label-primary);white-space:nowrap}
.CTX_compact .CTX_title{font-size:13px}
.CTX_sub{font-size:11px;color:var(--dsw-alias-label-tertiary);display:flex;align-items:center;gap:5px;margin-top:2px;min-width:0}
.CTX_subText{overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.CTX_dot{width:6px;height:6px;border-radius:50%;background:var(--dsw-alias-label-tertiary);flex:none}
.CTX_dotOk{background:var(--dsw-alias-state-success-primary)}
.CTX_dotBad{background:var(--dsw-alias-state-error-primary)}
.CTX_dotBusy{background:var(--dsw-alias-state-warn-primary);animation:CTX_pulse 1.2s ease-in-out infinite}
@keyframes CTX_pulse{0%,100%{opacity:.35}50%{opacity:1}}
.CTX_actions{display:flex;align-items:center;gap:6px;flex-wrap:wrap;flex:none}
.CTX_btn{font-size:12px;line-height:1;min-height:28px;padding:7px 10px;border-radius:8px;border:.5px solid var(--dsw-alias-border-l2);background:transparent;color:var(--dsw-alias-label-secondary);cursor:pointer;white-space:nowrap;display:inline-flex;align-items:center;justify-content:center;gap:6px}
.CTX_btn:hover:not(:disabled){color:var(--dsw-alias-label-primary);background:var(--dsw-alias-interactive-bg-hover)}
.CTX_btn:disabled{opacity:.5;cursor:default}
.CTX_btn:focus-visible{outline:1.5px solid var(--dsw-alias-brand-primary);outline-offset:1px}
.CTX_btnPrimary{background:var(--dsw-alias-state-business-primary);border-color:transparent;color:var(--dsw-alias-label-on-color)}
.CTX_btnPrimary:hover:not(:disabled){background:var(--dsw-alias-state-business-primary);filter:brightness(.92);color:var(--dsw-alias-label-on-color)}
.CTX_btnSmall{font-size:11px;min-height:24px;padding:5px 8px;border-radius:7px}
.CTX_compact .CTX_btn{font-size:11px;min-height:26px;padding:6px 8px}
.CTX_compact .CTX_btnSmall{min-height:22px;padding:4px 7px}
.CTX_tabs{display:flex;gap:2px;border-bottom:.5px solid var(--dsw-alias-border-l2);margin-bottom:11px;overflow-x:auto;scrollbar-width:none}
.CTX_tabs::-webkit-scrollbar{display:none}
.CTX_tab{appearance:none;border:0;border-bottom:1.5px solid transparent;margin-bottom:-.5px;background:transparent;color:var(--dsw-alias-label-secondary);font-size:12px;line-height:1;padding:8px 9px;cursor:pointer;white-space:nowrap;border-radius:6px 6px 0 0}
.CTX_tab:hover{color:var(--dsw-alias-label-primary)}
.CTX_tabOn{color:var(--dsw-alias-label-primary);border-bottom-color:var(--dsw-alias-brand-primary);font-weight:600}
.CTX_compact .CTX_tab{font-size:11px;padding:7px 7px}
.CTX_tab:focus-visible{outline:1.5px solid var(--dsw-alias-brand-primary);outline-offset:-2px}
.CTX_tabPanel{min-width:0}
.CTX_stack{display:flex;flex-direction:column;gap:10px;min-width:0}
.CTX_notice{margin-bottom:10px}
.CTX_cards{display:grid;grid-template-columns:repeat(auto-fit,minmax(260px,1fr));gap:10px;align-items:start}
.CTX_compact .CTX_cards{grid-template-columns:minmax(0,1fr)}
.CTX_card{background:var(--dsw-alias-bg-layer-1);border:.5px solid var(--dsw-alias-border-l2);border-radius:12px;padding:10px 11px;min-width:0}
.CTX_cardHead{display:flex;align-items:center;justify-content:space-between;gap:8px;margin-bottom:8px;min-width:0}
.CTX_cardTitle{font-size:12px;font-weight:600;color:var(--dsw-alias-label-primary);line-height:1.3;min-width:0}
.CTX_compact .CTX_cardTitle{font-size:11px}
.CTX_cardMeta{font-size:11px;color:var(--dsw-alias-label-tertiary);font-family:var(--dsw-font-mono);white-space:nowrap}
.CTX_seg{display:inline-flex;align-items:center;gap:2px;padding:2px;border:.5px solid var(--dsw-alias-border-l2);border-radius:8px;background:var(--dsw-alias-bg-layer-1);flex:none}
.CTX_segBtn{appearance:none;border:0;background:transparent;color:var(--dsw-alias-label-secondary);font-size:11px;line-height:1;padding:4px 8px;border-radius:6px;cursor:pointer;white-space:nowrap}
.CTX_segBtn:hover{color:var(--dsw-alias-label-primary)}
.CTX_segBtnOn{background:var(--dsw-alias-interactive-bg-active);color:var(--dsw-alias-label-primary);font-weight:600}
.CTX_segBtn:focus-visible{outline:1.5px solid var(--dsw-alias-brand-primary);outline-offset:1px}
.CTX_metrics{display:grid;grid-template-columns:repeat(auto-fit,minmax(112px,1fr));gap:8px}
.CTX_metric{background:var(--dsw-alias-bg-layer-1);border:.5px solid var(--dsw-alias-border-l2);border-radius:11px;padding:9px 10px;min-width:0}
.CTX_metricLabel{font-size:10px;line-height:1.3;color:var(--dsw-alias-label-tertiary);margin-bottom:3px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.CTX_metricValue{font-size:19px;font-weight:600;line-height:1.2;letter-spacing:-.02em;color:var(--dsw-alias-label-primary);overflow-wrap:anywhere}
.CTX_compact .CTX_metricValue{font-size:16px}
.CTX_bars{display:flex;flex-direction:column;gap:7px}
.CTX_barRow{display:grid;grid-template-columns:70px minmax(0,1fr) auto;align-items:center;gap:7px}
.CTX_compact .CTX_barRow{grid-template-columns:58px minmax(0,1fr) auto}
.CTX_barLabel{display:inline-flex;align-items:center;gap:5px;min-width:0;font-size:11px;color:var(--dsw-alias-label-secondary)}
.CTX_barName{overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.CTX_barDot{width:6px;height:6px;border-radius:50%;background:currentColor;flex:none}
.CTX_barTrack{display:block;height:7px;border-radius:999px;background:var(--dsw-alias-bg-layer-3);overflow:hidden;min-width:24px}
.CTX_barTrackFlat{height:6px}
.CTX_barFill{display:block;height:100%;border-radius:inherit;background:currentColor;transition:width .2s ease}
.CTX_barValue{font-family:var(--dsw-font-mono);font-size:10px;color:var(--dsw-alias-label-tertiary);white-space:nowrap;text-align:right;min-width:36px}
.CTX_tone_doc{color:var(--dsw-alias-state-business-primary)}
.CTX_tone_session{color:var(--dsw-alias-label-secondary)}
.CTX_tone_skill{color:var(--dsw-alias-state-success-primary)}
.CTX_tone_memory{color:var(--dsw-alias-state-warn-primary)}
.CTX_tone_instruction{color:var(--dsw-alias-brand-primary)}
.CTX_tone_fact{color:var(--dsw-alias-state-success-primary)}
.CTX_tone_other{color:var(--dsw-alias-label-tertiary)}
.CTX_sources{display:flex;flex-direction:column;gap:7px}
.CTX_source{display:flex;flex-direction:column;gap:2px;padding:7px 8px;border:.5px solid var(--dsw-alias-border-l3);border-radius:8px;background:var(--dsw-alias-bg-layer-2);min-width:0}
.CTX_sourceTop{display:flex;align-items:center;justify-content:space-between;gap:6px;min-width:0}
.CTX_sourceType{font-family:var(--dsw-font-mono);font-size:11px;color:var(--dsw-alias-label-primary);overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.CTX_path{font-family:var(--dsw-font-mono);font-size:10px;line-height:1.45;color:var(--dsw-alias-label-tertiary);overflow-wrap:anywhere;word-break:break-word}
.CTX_kv{display:flex;flex-direction:column;gap:5px;min-width:0}
.CTX_kvRow{display:grid;grid-template-columns:76px minmax(0,1fr);gap:8px;align-items:start;font-size:11px;line-height:1.45}
.CTX_compact .CTX_kvRow{grid-template-columns:62px minmax(0,1fr);gap:6px;font-size:10.5px}
.CTX_kvLabel{color:var(--dsw-alias-label-tertiary)}
.CTX_kvValue{color:var(--dsw-alias-label-secondary);min-width:0;overflow-wrap:anywhere}
.CTX_chips{display:inline-flex;flex-wrap:wrap;gap:4px}
.CTX_chip{font-family:var(--dsw-font-mono);font-size:10px;line-height:1.35;padding:1px 5px;border-radius:5px;background:var(--dsw-alias-bg-layer-2);border:.5px solid var(--dsw-alias-border-l3);color:var(--dsw-alias-label-secondary);white-space:nowrap}
.CTX_badges{display:flex;flex-wrap:wrap;gap:4px;align-items:center}
.CTX_badge{display:inline-flex;align-items:center;font-size:10px;line-height:1.35;padding:1px 6px;border-radius:999px;border:.5px solid var(--dsw-alias-border-l3);background:var(--dsw-alias-bg-layer-2);color:var(--dsw-alias-label-secondary);white-space:nowrap}
.CTX_item{display:flex;flex-direction:column;gap:5px;padding:9px 10px;border:.5px solid var(--dsw-alias-border-l2);border-radius:10px;background:var(--dsw-alias-bg-layer-1);min-width:0}
.CTX_itemTop{display:flex;align-items:flex-start;justify-content:space-between;gap:8px;min-width:0}
.CTX_itemTopMain{display:inline-flex;flex-wrap:wrap;align-items:center;gap:4px;min-width:0}
.CTX_clickable{cursor:pointer;transition:border-color .15s ease,background .15s ease}
.CTX_clickable:hover{border-color:var(--dsw-alias-border-l3);background:var(--dsw-alias-interactive-bg-hover)}
.CTX_clickable:focus-visible{outline:1.5px solid var(--dsw-alias-brand-primary);outline-offset:1px}
.CTX_itemTitle{font-size:12px;font-weight:600;line-height:1.4;color:var(--dsw-alias-label-primary);overflow-wrap:anywhere}
.CTX_compact .CTX_itemTitle{font-size:11px}
.CTX_preview{font-size:11px;line-height:1.55;color:var(--dsw-alias-label-secondary);white-space:pre-wrap;overflow-wrap:anywhere;display:-webkit-box;-webkit-line-clamp:3;-webkit-box-orient:vertical;overflow:hidden}
.CTX_pre{font-family:var(--dsw-font-mono);font-size:10.5px;line-height:1.55;color:var(--dsw-alias-label-secondary);background:var(--dsw-alias-bg-layer-2);border:.5px solid var(--dsw-alias-border-l3);border-radius:8px;padding:8px 9px;margin:0;white-space:pre-wrap;overflow-wrap:anywhere;word-break:break-word;max-height:340px;overflow:auto}
.CTX_json{font-family:var(--dsw-font-mono);font-size:10px;line-height:1.5;color:var(--dsw-alias-label-tertiary);background:var(--dsw-alias-bg-layer-2);border:.5px solid var(--dsw-alias-border-l3);border-radius:8px;padding:8px 9px;margin:6px 0 0;white-space:pre-wrap;overflow-wrap:anywhere;max-height:240px;overflow:auto}
.CTX_itemActions{display:flex;align-items:center;gap:8px;flex-wrap:wrap;margin-top:1px}
.CTX_score{font-family:var(--dsw-font-mono);font-size:10px;line-height:1.35;color:var(--dsw-alias-label-tertiary);white-space:nowrap;flex:none}
.CTX_meta{font-size:10px;line-height:1.35;color:var(--dsw-alias-label-tertiary);overflow-wrap:anywhere}
.CTX_mono{font-family:var(--dsw-font-mono);font-size:10px;line-height:1.4;color:var(--dsw-alias-label-tertiary)}
.CTX_idShort{overflow:hidden;text-overflow:ellipsis;white-space:nowrap;min-width:0}
.CTX_details{font-size:11px;color:var(--dsw-alias-label-tertiary);min-width:0}
.CTX_details summary{cursor:pointer;user-select:none;font-size:10.5px;color:var(--dsw-alias-label-tertiary);padding:2px 0}
.CTX_details summary:focus-visible{outline:1.5px solid var(--dsw-alias-brand-primary);outline-offset:1px;border-radius:4px}
.CTX_form{display:flex;flex-direction:column;gap:8px;background:var(--dsw-alias-bg-layer-1);border:.5px solid var(--dsw-alias-border-l2);border-radius:12px;padding:10px 11px;min-width:0}
.CTX_formGrid{display:grid;grid-template-columns:repeat(auto-fit,minmax(120px,1fr));gap:8px}
.CTX_formActions{display:flex;align-items:center;gap:6px;flex-wrap:wrap}
.CTX_field{display:flex;flex-direction:column;gap:4px;min-width:0}
.CTX_fieldLabel{font-size:10px;line-height:1.3;color:var(--dsw-alias-label-tertiary)}
.CTX_input,.CTX_select{width:100%;min-width:0;height:30px;padding:4px 8px;border:.5px solid var(--dsw-alias-border-l2);border-radius:8px;background:var(--dsw-alias-bg-layer-2);color:var(--dsw-alias-label-primary);font-size:12px;line-height:1.3;outline:none}
.CTX_select{padding-right:6px}
.CTX_input::placeholder{color:var(--dsw-alias-label-tertiary)}
.CTX_input:focus,.CTX_select:focus{border-color:var(--dsw-alias-brand-primary)}
.CTX_compact .CTX_input,.CTX_compact .CTX_select{height:28px;font-size:11px}
.CTX_toolbar{display:flex;align-items:center;justify-content:space-between;gap:8px;min-height:18px}
.CTX_toolbarInfo{font-size:11px;color:var(--dsw-alias-label-tertiary)}
.CTX_pager{display:flex;align-items:center;justify-content:space-between;gap:8px;padding-top:2px}
.CTX_pageInfo{font-size:11px;color:var(--dsw-alias-label-tertiary);font-variant-numeric:tabular-nums}
.CTX_detailBar{display:flex;align-items:center;gap:8px;min-width:0}
.CTX_detailHead{display:flex;flex-direction:column;gap:6px}
.CTX_detailTitle{font-size:15px;font-weight:600;line-height:1.35;color:var(--dsw-alias-label-primary);overflow-wrap:anywhere}
.CTX_compact .CTX_detailTitle{font-size:13px}
.CTX_muted{font-size:11px;line-height:1.55;color:var(--dsw-alias-label-tertiary);overflow-wrap:anywhere}
.CTX_empty{padding:18px 10px;text-align:center;color:var(--dsw-alias-label-tertiary);font-size:11px;line-height:1.5;border:.5px dashed var(--dsw-alias-border-l2);border-radius:10px}
.CTX_loading{display:flex;align-items:center;gap:6px;color:var(--dsw-alias-label-tertiary);font-size:11px;padding:8px 2px}
.CTX_spinner{width:10px;height:10px;border:1.5px solid var(--dsw-alias-border-l3);border-top-color:var(--dsw-alias-brand-primary);border-radius:50%;animation:CTX_spin .8s linear infinite;flex:none}
@keyframes CTX_spin{to{transform:rotate(360deg)}}
.CTX_alert{display:block;padding:7px 9px;border-radius:8px;border:.5px solid currentColor;background:var(--dsw-alias-bg-layer-2);font-size:11px;line-height:1.5;overflow-wrap:anywhere}
.CTX_alertWarn{color:var(--dsw-alias-state-warn-primary)}
.CTX_alertError{color:var(--dsw-alias-state-error-primary)}
.CTX_alertSuccess{color:var(--dsw-alias-state-success-primary)}
.CTX_controlRow{display:flex;align-items:center;justify-content:space-between;gap:8px;flex-wrap:wrap}
.CTX_cacheList{display:flex;flex-direction:column;gap:9px}
.CTX_cacheRow{display:flex;flex-direction:column;gap:4px;min-width:0}
.CTX_cacheRowHead{display:flex;align-items:center;justify-content:space-between;gap:8px;min-width:0}
.CTX_cacheSess{font-family:var(--dsw-font-mono);font-size:10px;color:var(--dsw-alias-label-secondary);overflow:hidden;text-overflow:ellipsis;white-space:nowrap;min-width:0}
.CTX_cacheRate{font-family:var(--dsw-font-mono);font-size:10px;color:var(--dsw-alias-label-tertiary);white-space:nowrap;flex:none}
.CTX_cacheRowMeta{font-size:10px;line-height:1.45;color:var(--dsw-alias-label-tertiary);overflow-wrap:anywhere}
.CTX_dockWrap{display:flex;justify-content:flex-end;padding:2px 0 0}
.CTX_dock{display:inline-flex;align-items:center;gap:5px;font-size:11px;line-height:1;padding:5px 8px;border-radius:999px;border:.5px solid var(--dsw-alias-border-l2);background:var(--dsw-alias-bg-layer-1);color:var(--dsw-alias-label-tertiary);cursor:pointer;font-family:var(--dsw-font-family);min-height:24px}
.CTX_dock:hover{color:var(--dsw-alias-label-primary);background:var(--dsw-alias-bg-layer-2)}
.CTX_dock:focus-visible{outline:1.5px solid var(--dsw-alias-brand-primary);outline-offset:1px}
`

    const zh = {
      title: 'Context Engine',
      nav: '上下文引擎',
      paneTitle: 'Context Engine',
      guideTitle: '上下文引擎',
      guideDesc: '查看索引内容、来源分布、检索与装配、归档和缓存统计。',
      dock: '引擎',
      dockHint: '打开上下文引擎面板',
      refresh: '刷新',
      reindex: '重建索引',
      reindexing: '重建中…',
      reindexOk: '索引已重建：{chunks} 个内容块',
      countSummary: '{chunks} 个内容块 · {tokens} tokens',
      statusOk: '引擎就绪',
      statusErr: '引擎不可用',
      loading: '加载中…',
      loadFailed: '加载失败：{msg}',
      tabOverview: '概览',
      tabSearch: '检索与装配',
      tabChunks: '内容库',
      tabArchive: '归档',
      tabCache: '缓存',
      metricChunks: '内容块',
      metricTokens: '总 Token',
      metricSources: '数据来源',
      metricIndexed: '最近索引',
      kindDistribution: '内容类型分布',
      byBlocks: '块数',
      byTokens: 'Token',
      kindDoc: '文档',
      kindInstruction: '指令',
      kindMemory: '记忆',
      kindSession: '会话',
      kindSkill: '技能',
      kindFact: '事实',
      scopePersonal: '个人',
      scopeProject: '项目',
      scopeGlobal: '全局',
      sourcesTitle: '数据来源',
      emptySources: '没有已注册的数据来源',
      typeLabel: '类型',
      pathLabel: '路径',
      locatorLabel: '定位',
      sourceLabel: '来源',
      retrievalTitle: '检索配置',
      strategies: '策略',
      fusion: '融合',
      weights: '权重',
      available: '可用检索器',
      rrfK: 'RRF k',
      engineConfigTitle: '引擎配置',
      budget: '默认预算',
      halfLife: '半衰期',
      daysValue: '{n} 天',
      dupThreshold: '去重阈值',
      autoRefresh: '自动刷新',
      on: '开',
      off: '关',
      refreshInterval: '刷新间隔',
      secondsValue: '{n} 秒',
      compressModel: '压缩模型',
      fallback: '兜底',
      archiveDir: '归档目录',
      invalidSkillsWarn: '有 {n} 个技能文件校验未通过',
      searchMode: '检索',
      assembleMode: '装配',
      queryLabel: '查询',
      queryPlaceholder: '输入关键词或问题…',
      fieldKind: '类型',
      fieldScope: '范围',
      fieldLimit: '返回条数',
      fieldBudget: 'Token 预算',
      allKinds: '全部类型',
      allScopes: '全部范围',
      searchSubmit: '检索',
      assembleSubmit: '装配',
      noSearch: '输入关键词后点击“检索”',
      noAssemble: '输入问题后点击“装配”',
      searchEmpty: '没有检索到相关内容',
      resultsTitle: '检索结果',
      resultCount: '{n} 条结果',
      assembleTitle: '装配结果',
      assembleSummary: '已用 {used} / {budget} tokens · {chunks} 个内容块',
      dropped: '丢弃 {n} 个候选',
      truncated: '结果已截断',
      violationSummary: '受保护分组提示（{n} 条）',
      packedText: '装配文本',
      assembledChunks: '已选内容块',
      expand: '展开',
      collapse: '收起',
      explain: '打分说明',
      scoreLabel: '分数',
      tokenCount: '{n} tokens',
      tokenEstimateLabel: 'Token 估算',
      chunksFilterPlaceholder: '按标题、内容、路径或标签过滤…',
      filter: '筛选',
      clear: '清除',
      pageInfo: '第 {page} / {pages} 页',
      prev: '上一页',
      next: '下一页',
      totalChunks: '共 {n} 个内容块',
      noChunks: '没有匹配的内容块',
      back: '返回',
      untitled: '未命名',
      none: '无',
      contentSection: '内容',
      provenanceTitle: '来源信息',
      tagsLabel: '标签',
      fidelityLabel: '保真度',
      groupIdLabel: '分组',
      createdAt: '创建时间',
      updatedAt: '更新时间',
      metadataLabel: '元信息',
      priorityLabel: '优先级',
      idLabel: 'ID',
      archiveEntries: '归档条目',
      archiveSearchPlaceholder: '搜索归档原文…',
      archiveSearchResults: '搜索结果',
      archiveSearchFor: '关键词：{q}',
      archiveSearchEmpty: '没有匹配的归档条目',
      archiveListEmpty: '还没有归档条目',
      archiveUntitled: '未命名归档',
      archiveEntryMeta: '原文 {src} tokens → 压缩 {dst} tokens · {ratio}',
      archiveScore: '相关度 {score}',
      archiveMeta: '归档信息',
      archiveRestored: '恢复的原文',
      archiveModel: '模型',
      archiveSourceTokens: '原文 Token',
      archiveCompressedTokens: '压缩后 Token',
      archiveRatio: '压缩比',
      archiveBytes: '占用大小',
      cacheDaysLabel: '统计区间',
      cacheDaysValue: '{n} 天',
      cacheDescription: '提示词缓存命中率 = 缓存读取 / (输入 + 缓存读取)，数据来自 DSH 会话日志。',
      cacheHitRate: '命中率',
      cacheRequests: '请求数',
      cacheSessions: '会话数',
      cachePrefixBreaks: '前缀断裂',
      cacheReadTokens: '缓存读取 Token',
      cacheBilledTokens: '计费提示词 Token',
      cacheFirstNote: '首次统计需要读取会话日志，可能耗时数秒；结果会缓存几分钟。',
      cacheCachedAt: '统计结果缓存于 {age} 秒前',
      cacheTopSessions: '命中率最高的会话',
      cacheNoSessions: '该区间内没有会话记录',
      cacheRowMeta: '{requests} 次请求 · 最近命中 {last} · 前缀断裂 {breaks}',
    }

    const en = {
      title: 'Context Engine',
      nav: 'Context Engine',
      paneTitle: 'Context Engine',
      guideTitle: 'Context Engine',
      guideDesc: 'Browse indexed content, sources, retrieval and assembly, archive and cache statistics.',
      dock: 'Engine',
      dockHint: 'Open the Context Engine panel',
      refresh: 'Refresh',
      reindex: 'Rebuild index',
      reindexing: 'Rebuilding…',
      reindexOk: 'Index rebuilt: {chunks} chunks',
      countSummary: '{chunks} chunks · {tokens} tokens',
      statusOk: 'Engine ready',
      statusErr: 'Engine unavailable',
      loading: 'Loading…',
      loadFailed: 'Load failed: {msg}',
      tabOverview: 'Overview',
      tabSearch: 'Search & assemble',
      tabChunks: 'Chunks',
      tabArchive: 'Archive',
      tabCache: 'Cache',
      metricChunks: 'Chunks',
      metricTokens: 'Total tokens',
      metricSources: 'Sources',
      metricIndexed: 'Indexed',
      kindDistribution: 'Chunks by kind',
      byBlocks: 'Blocks',
      byTokens: 'Tokens',
      kindDoc: 'Doc',
      kindInstruction: 'Instruction',
      kindMemory: 'Memory',
      kindSession: 'Session',
      kindSkill: 'Skill',
      kindFact: 'Fact',
      scopePersonal: 'Personal',
      scopeProject: 'Project',
      scopeGlobal: 'Global',
      sourcesTitle: 'Sources',
      emptySources: 'No sources registered',
      typeLabel: 'Type',
      pathLabel: 'Path',
      locatorLabel: 'Locator',
      sourceLabel: 'Source',
      retrievalTitle: 'Retrieval',
      strategies: 'Strategies',
      fusion: 'Fusion',
      weights: 'Weights',
      available: 'Available',
      rrfK: 'RRF k',
      engineConfigTitle: 'Engine config',
      budget: 'Default budget',
      halfLife: 'Half-life',
      daysValue: '{n} days',
      dupThreshold: 'Dedup threshold',
      autoRefresh: 'Auto refresh',
      on: 'On',
      off: 'Off',
      refreshInterval: 'Refresh interval',
      secondsValue: '{n} s',
      compressModel: 'Compression model',
      fallback: 'Fallback',
      archiveDir: 'Archive dir',
      invalidSkillsWarn: '{n} skill files failed validation',
      searchMode: 'Search',
      assembleMode: 'Assemble',
      queryLabel: 'Query',
      queryPlaceholder: 'Enter keywords or a question…',
      fieldKind: 'Kind',
      fieldScope: 'Scope',
      fieldLimit: 'Limit',
      fieldBudget: 'Token budget',
      allKinds: 'All kinds',
      allScopes: 'All scopes',
      searchSubmit: 'Search',
      assembleSubmit: 'Assemble',
      noSearch: 'Enter keywords, then click Search',
      noAssemble: 'Enter a question, then click Assemble',
      searchEmpty: 'No matching chunks found',
      resultsTitle: 'Results',
      resultCount: '{n} results',
      assembleTitle: 'Assembly',
      assembleSummary: 'Used {used} / {budget} tokens · {chunks} chunks',
      dropped: '{n} candidates dropped',
      truncated: 'Result was truncated',
      violationSummary: 'Protected-group notices ({n})',
      packedText: 'Assembled text',
      assembledChunks: 'Selected chunks',
      expand: 'Expand',
      collapse: 'Collapse',
      explain: 'Score explanation',
      scoreLabel: 'Score',
      tokenCount: '{n} tokens',
      tokenEstimateLabel: 'Token estimate',
      chunksFilterPlaceholder: 'Filter title, content, path or tags…',
      filter: 'Filter',
      clear: 'Clear',
      pageInfo: 'Page {page} / {pages}',
      prev: 'Prev',
      next: 'Next',
      totalChunks: '{n} chunks',
      noChunks: 'No matching chunks',
      back: 'Back',
      untitled: 'Untitled',
      none: 'None',
      contentSection: 'Content',
      provenanceTitle: 'Provenance',
      tagsLabel: 'Tags',
      fidelityLabel: 'Fidelity',
      groupIdLabel: 'Group',
      createdAt: 'Created',
      updatedAt: 'Updated',
      metadataLabel: 'Metadata',
      priorityLabel: 'Priority',
      idLabel: 'ID',
      archiveEntries: 'Archive entries',
      archiveSearchPlaceholder: 'Search archive text…',
      archiveSearchResults: 'Search results',
      archiveSearchFor: 'Keyword: {q}',
      archiveSearchEmpty: 'No matching archive entries',
      archiveListEmpty: 'No archive entries yet',
      archiveUntitled: 'Untitled archive',
      archiveEntryMeta: 'Source {src} tokens → compressed {dst} tokens · {ratio}',
      archiveScore: 'Relevance {score}',
      archiveMeta: 'Archive info',
      archiveRestored: 'Restored original',
      archiveModel: 'Model',
      archiveSourceTokens: 'Source tokens',
      archiveCompressedTokens: 'Compressed tokens',
      archiveRatio: 'Compression ratio',
      archiveBytes: 'Disk size',
      cacheDaysLabel: 'Window',
      cacheDaysValue: '{n} days',
      cacheDescription: 'Prompt-cache hit rate = cache reads / (input + cache reads), from DSH session logs.',
      cacheHitRate: 'Hit rate',
      cacheRequests: 'Requests',
      cacheSessions: 'Sessions',
      cachePrefixBreaks: 'Prefix breaks',
      cacheReadTokens: 'Cache read tokens',
      cacheBilledTokens: 'Billed prompt tokens',
      cacheFirstNote: 'The first report reads session logs and may take a few seconds; results are cached for a few minutes.',
      cacheCachedAt: 'Cached {age} s ago',
      cacheTopSessions: 'Top sessions by hit rate',
      cacheNoSessions: 'No sessions in this window',
      cacheRowMeta: '{requests} requests · last hit {last} · prefix breaks {breaks}',
    }

    function messageOf(err) {
      if (err && typeof err.message === 'string' && err.message) return err.message
      return String(err)
    }

    function toText(value) {
      if (typeof value === 'string') return value
      if (value === null || value === undefined) return ''
      try {
        return JSON.stringify(value, null, 2)
      } catch (err) {
        return String(value)
      }
    }

    function fmtNum(value) {
      const n = Number(value)
      if (!Number.isFinite(n)) return '0'
      return Math.round(n).toLocaleString('en-US')
    }

    function trimZeros(value) {
      return value.replace(/\.?0+$/, '')
    }

    function fmtCompact(value) {
      const n = Number(value) || 0
      if (n >= 1e9) return trimZeros((n / 1e9).toFixed(1)) + 'B'
      if (n >= 1e6) return trimZeros((n / 1e6).toFixed(2)) + 'M'
      if (n >= 1e3) return trimZeros((n / 1e3).toFixed(1)) + 'K'
      return fmtNum(n)
    }

    function fmtPct(rate) {
      const n = Number(rate)
      if (!Number.isFinite(n)) return '—'
      return (n * 100).toFixed(1) + '%'
    }

    function fmtScore(score) {
      const n = Number(score)
      if (!Number.isFinite(n)) return '—'
      return n.toFixed(4)
    }

    function fmtRatio(source, compressed) {
      const src = Number(source)
      const dst = Number(compressed)
      if (!Number.isFinite(src) || !Number.isFinite(dst) || dst <= 0 || src <= 0) return '—'
      return (src / dst).toFixed(1) + '×'
    }

    function fmtBytes(value) {
      const n = Number(value)
      if (!Number.isFinite(n) || n < 0) return '—'
      if (n < 1024) return Math.round(n) + ' B'
      if (n < 1024 * 1024) return (n / 1024).toFixed(1) + ' KB'
      return (n / (1024 * 1024)).toFixed(1) + ' MB'
    }

    function dateOf(value) {
      if (value === null || value === undefined || value === '') return null
      const n = Number(value)
      if (!Number.isFinite(n) || n <= 0) return null
      const date = new Date(n > 1e12 ? n : n * 1000)
      return Number.isNaN(date.getTime()) ? null : date
    }

    function pad2(value) {
      return String(value).padStart(2, '0')
    }

    function fmtTime(value) {
      const date = dateOf(value)
      return date ? date.toLocaleString() : '—'
    }

    function fmtShortTime(value) {
      const date = dateOf(value)
      if (!date) return '—'
      return pad2(date.getMonth() + 1) + '-' + pad2(date.getDate()) + ' ' + pad2(date.getHours()) + ':' + pad2(date.getMinutes())
    }

    function previewText(text, max) {
      const raw = typeof text === 'string' ? text : ''
      const flat = raw.replace(/\s+/g, ' ').trim()
      const limit = max || 280
      if (flat.length <= limit) return flat
      return flat.slice(0, limit).trimEnd() + '…'
    }

    function provenanceText(chunk) {
      const prov = chunk && chunk.provenance ? chunk.provenance : {}
      const base = prov.path || prov.source || ''
      if (prov.locator) return base ? base + ' · ' + prov.locator : String(prov.locator)
      return base ? String(base) : ''
    }

    function shortId(value) {
      const text = String(value || '')
      return text.length > 14 ? text.slice(0, 12) + '…' : text
    }

    function formatSourcePath(value) {
      if (Array.isArray(value)) return value.map(String).join(' · ')
      return value ? String(value) : ''
    }

    function intOr(value, fallback, min, max) {
      const n = parseInt(String(value), 10)
      if (!Number.isFinite(n)) return fallback
      return Math.min(max, Math.max(min, n))
    }

    function kindLabel(kind, t) {
      switch (kind) {
        case 'doc': return t('kindDoc')
        case 'instruction': return t('kindInstruction')
        case 'memory': return t('kindMemory')
        case 'session': return t('kindSession')
        case 'skill': return t('kindSkill')
        case 'fact': return t('kindFact')
        default: return kind ? String(kind) : '—'
      }
    }

    function scopeLabel(scope, t) {
      switch (scope) {
        case 'personal': return t('scopePersonal')
        case 'project': return t('scopeProject')
        case 'global': return t('scopeGlobal')
        default: return scope ? String(scope) : ''
      }
    }

    function kindTone(kind) {
      switch (kind) {
        case 'doc': case 'instruction': case 'memory': case 'session': case 'skill': case 'fact':
          return 'CTX_tone_' + kind
        default:
          return 'CTX_tone_other'
      }
    }

    function clickProps(action) {
      return {
        role: 'button',
        tabIndex: 0,
        onClick: action,
        onKeyDown: (event) => {
          if (event.target !== event.currentTarget) return
          if (event.key === 'Enter' || event.key === ' ') {
            event.preventDefault()
            action()
          }
        },
      }
    }

    async function rpc(method, path, query, body, signal) {
      const response = await fetch(ROUTE, {
        method: 'POST',
        credentials: 'same-origin',
        headers: { 'content-type': 'application/json' },
        body: JSON.stringify({ method, path, query: query || undefined, body: body === undefined ? undefined : body }),
        signal,
      })
      const text = await response.text()
      let payload = null
      try {
        payload = text ? JSON.parse(text) : null
      } catch (err) {
        payload = null
      }
      if (!response.ok) {
        const message = payload && typeof payload === 'object' && typeof payload.error === 'string'
          ? payload.error
          : 'HTTP ' + response.status
        throw new Error(message)
      }
      if (payload === null) throw new Error('empty response')
      return payload
    }

    function useAsync(loader, key) {
      const [state, setState] = useState({ data: null, status: 'loading', error: '' })
      const [nonce, setNonce] = useState(0)
      const loaderRef = useRef(loader)
      loaderRef.current = loader

      useEffect(() => {
        const controller = new AbortController()
        let alive = true
        setState(prev => ({ ...prev, status: 'loading', error: '' }))
        let pending
        try {
          pending = Promise.resolve(loaderRef.current(controller.signal))
        } catch (err) {
          pending = Promise.reject(err)
        }
        pending.then((data) => {
          if (alive) setState({ data, status: 'done', error: '' })
        }).catch((err) => {
          if (!alive || (err && err.name === 'AbortError')) return
          setState(prev => ({ ...prev, status: 'error', error: messageOf(err) }))
        })
        return () => {
          alive = false
          controller.abort()
        }
      }, [key, nonce])

      return { ...state, reload: () => setNonce(n => n + 1) }
    }

    function DatabaseIcon({ size, active }) {
      const s = size || 16
      return h('svg', {
        width: s,
        height: s,
        viewBox: '0 0 24 24',
        fill: 'none',
        stroke: 'currentColor',
        strokeWidth: active ? 2 : 1.6,
        strokeLinecap: 'round',
        strokeLinejoin: 'round',
        'aria-hidden': true,
      },
        h('ellipse', { cx: 12, cy: 5, rx: 7, ry: 3 }),
        h('path', { d: 'M5 5v6c0 1.66 3.13 3 7 3s7-1.34 7-3V5' }),
        h('path', { d: 'M5 11v6c0 1.66 3.13 3 7 3s7-1.34 7-3V11' }),
      )
    }

    function Alert({ tone, children }) {
      const cls = tone === 'error'
        ? 'CTX_alert CTX_alertError'
        : tone === 'success'
          ? 'CTX_alert CTX_alertSuccess'
          : 'CTX_alert CTX_alertWarn'
      return h('div', { className: cls, role: tone === 'error' ? 'alert' : 'status' }, children)
    }

    function Loading({ text }) {
      return h('div', { className: 'CTX_loading', role: 'status' },
        h('span', { className: 'CTX_spinner', 'aria-hidden': true }),
        h('span', null, text),
      )
    }

    function Empty({ text }) {
      return h('div', { className: 'CTX_empty' }, text)
    }

    function Card({ title, actions, children }) {
      const hasHead = title !== undefined || actions !== undefined
      return h('section', { className: 'CTX_card' },
        hasHead
          ? h('div', { className: 'CTX_cardHead' },
            h('div', { className: 'CTX_cardTitle' }, title),
            actions,
          )
          : null,
        children,
      )
    }

    function KV({ label, children }) {
      return h('div', { className: 'CTX_kvRow' },
        h('span', { className: 'CTX_kvLabel' }, label),
        h('span', { className: 'CTX_kvValue' }, children),
      )
    }

    function Chips({ items }) {
      const list = Array.isArray(items) ? items : []
      if (!list.length) return null
      return h('span', { className: 'CTX_chips' },
        list.map((item, index) => h('span', { className: 'CTX_chip', key: String(index) + ':' + String(item) }, String(item))),
      )
    }

    function Metric({ label, value, title }) {
      return h('div', { className: 'CTX_metric', title },
        h('div', { className: 'CTX_metricLabel' }, label),
        h('div', { className: 'CTX_metricValue' }, value),
      )
    }

    function BranchSelect({ value, onChange, options }) {
      return h('div', { className: 'CTX_seg', role: 'group' },
        options.map(option => h('button', {
          key: option.value,
          type: 'button',
          className: 'CTX_segBtn' + (value === option.value ? ' CTX_segBtnOn' : ''),
          'aria-pressed': value === option.value,
          onClick: () => onChange(option.value),
        }, option.label)),
      )
    }

    function Field({ label, children }) {
      return h('label', { className: 'CTX_field' },
        h('span', { className: 'CTX_fieldLabel' }, label),
        children,
      )
    }

    function KindBars({ byKind, tokenByKind, metric, t }) {
      const rows = Object.keys(byKind || {}).map(kind => ({
        kind,
        blocks: Number((byKind || {})[kind]) || 0,
        tokens: Number((tokenByKind || {})[kind]) || 0,
      })).sort((left, right) => metric === 'tokens'
        ? right.tokens - left.tokens
        : right.blocks - left.blocks)

      if (!rows.length) return h(Empty, { text: t('none') })
      const max = rows.reduce((top, row) => Math.max(top, metric === 'tokens' ? row.tokens : row.blocks), 0) || 1

      return h('div', { className: 'CTX_bars' },
        rows.map((row) => {
          const value = metric === 'tokens' ? row.tokens : row.blocks
          const width = Math.max(value > 0 ? 3 : 0, Math.round((value / max) * 100))
          const title = kindLabel(row.kind, t) + ' · ' + fmtNum(row.blocks) + ' ' + t('byBlocks') + ' · ' + fmtNum(row.tokens) + ' ' + t('byTokens')
          return h('div', { className: 'CTX_barRow', key: row.kind, title },
            h('span', { className: 'CTX_barLabel' },
              h('span', { className: 'CTX_barDot ' + kindTone(row.kind), 'aria-hidden': true }),
              h('span', { className: 'CTX_barName' }, kindLabel(row.kind, t)),
            ),
            h('span', { className: 'CTX_barTrack' },
              h('span', { className: 'CTX_barFill ' + kindTone(row.kind), style: { width: width + '%' } }),
            ),
            h('span', { className: 'CTX_barValue' }, metric === 'tokens' ? fmtCompact(row.tokens) : fmtNum(row.blocks)),
          )
        }),
      )
    }

    function Overview({ stats, loading, t }) {
      const [metric, setMetric] = useState('blocks')
      if (!stats) {
        return loading ? h(Loading, { text: t('loading') }) : h(Empty, { text: t('statusErr') })
      }

      const config = stats.config || {}
      const retrieval = stats.retrieval || config.retrieval || {}
      const sourceSpecs = Array.isArray(stats.source_specs) ? stats.source_specs : []
      const compress = config.compress || {}
      const compressModel = [compress.model, compress.model_name].filter(Boolean).join(' · ')
      const weightsText = Object.keys(retrieval.weights || {})
        .map(key => key + ' ' + retrieval.weights[key])
        .join(' · ')
      const invalidSkills = Number(stats.invalid_skills) || 0

      const metricToggle = h(BranchSelect, {
        value: metric,
        onChange: setMetric,
        options: [
          { value: 'blocks', label: t('byBlocks') },
          { value: 'tokens', label: t('byTokens') },
        ],
      })

      return h('div', { className: 'CTX_stack' },
        invalidSkills > 0 ? h(Alert, { tone: 'warn' }, t('invalidSkillsWarn', { n: fmtNum(invalidSkills) })) : null,
        h('div', { className: 'CTX_metrics' },
          h(Metric, { label: t('metricChunks'), value: fmtNum(stats.chunks) }),
          h(Metric, { label: t('metricTokens'), value: fmtNum(stats.total_tokens) }),
          h(Metric, { label: t('metricSources'), value: fmtNum(stats.sources) }),
          h(Metric, { label: t('metricIndexed'), value: fmtShortTime(stats.indexed_at), title: fmtTime(stats.indexed_at) }),
        ),
        h('div', { className: 'CTX_cards' },
          h(Card, { title: t('kindDistribution'), actions: metricToggle },
            h(KindBars, { byKind: stats.by_kind, tokenByKind: stats.tokens_by_kind, metric, t }),
          ),
          h(Card, {
            title: t('sourcesTitle'),
            actions: h('span', { className: 'CTX_cardMeta' }, fmtNum(sourceSpecs.length)),
          },
            sourceSpecs.length
              ? h('div', { className: 'CTX_sources' },
                sourceSpecs.map((spec, index) => {
                  const pathText = formatSourcePath(spec.path)
                  return h('div', { className: 'CTX_source', key: String(spec.type || 'source') + ':' + index },
                    h('div', { className: 'CTX_sourceTop' },
                      h('span', { className: 'CTX_sourceType' }, String(spec.type || 'unknown')),
                      spec.scope ? h('span', { className: 'CTX_badge' }, scopeLabel(spec.scope, t)) : null,
                    ),
                    pathText ? h('div', { className: 'CTX_path', title: pathText }, pathText) : null,
                  )
                }),
              )
              : h(Empty, { text: t('emptySources') }),
          ),
          h(Card, { title: t('retrievalTitle') },
            h('div', { className: 'CTX_kv' },
              h(KV, { label: t('strategies') },
                Array.isArray(retrieval.strategies) && retrieval.strategies.length
                  ? h(Chips, { items: retrieval.strategies })
                  : '—',
              ),
              h(KV, { label: t('fusion') }, retrieval.fusion || '—'),
              h(KV, { label: t('weights') }, weightsText || '—'),
              h(KV, { label: t('rrfK') }, retrieval.rrf_k !== undefined && retrieval.rrf_k !== null ? String(retrieval.rrf_k) : '—'),
              h(KV, { label: t('available') },
                Array.isArray(retrieval.available) && retrieval.available.length
                  ? h(Chips, { items: retrieval.available })
                  : '—',
              ),
            ),
          ),
          h(Card, { title: t('engineConfigTitle') },
            h('div', { className: 'CTX_kv' },
              h(KV, { label: t('budget') }, fmtNum(config.budget_tokens)),
              h(KV, { label: t('halfLife') }, config.half_life_days !== undefined && config.half_life_days !== null
                ? t('daysValue', { n: fmtNum(config.half_life_days) })
                : '—'),
              h(KV, { label: t('dupThreshold') }, config.dup_threshold !== undefined && config.dup_threshold !== null
                ? String(config.dup_threshold)
                : '—'),
              h(KV, { label: t('autoRefresh') }, config.auto_refresh === true
                ? t('on')
                : config.auto_refresh === false ? t('off') : '—'),
              h(KV, { label: t('refreshInterval') }, config.refresh_interval_seconds !== undefined && config.refresh_interval_seconds !== null
                ? t('secondsValue', { n: fmtNum(config.refresh_interval_seconds) })
                : '—'),
              h(KV, { label: t('compressModel') }, compressModel || '—'),
              h(KV, { label: t('fallback') }, compress.fallback || '—'),
              h(KV, { label: t('archiveDir') }, h('span', { className: 'CTX_path' }, config.archive_dir || '—')),
            ),
          ),
        ),
      )
    }

    function HitCard({ hit, t }) {
      const [open, setOpen] = useState(false)
      const content = typeof hit.content === 'string' ? hit.content : ''
      const pathText = provenanceText(hit)
      const explain = hit.explain

      return h('div', { className: 'CTX_item' },
        h('div', { className: 'CTX_itemTop' },
          h('span', { className: 'CTX_itemTopMain' },
            h('span', { className: 'CTX_badge ' + kindTone(hit.kind) }, kindLabel(hit.kind, t)),
            hit.scope ? h('span', { className: 'CTX_badge' }, scopeLabel(hit.scope, t)) : null,
            h('span', { className: 'CTX_badge', title: t('tokenEstimateLabel') }, t('tokenCount', { n: fmtNum(hit.token_estimate) })),
          ),
          h('span', { className: 'CTX_score' }, t('scoreLabel') + ' ' + fmtScore(hit.score)),
        ),
        h('div', { className: 'CTX_itemTitle' }, hit.title || t('untitled')),
        pathText ? h('div', { className: 'CTX_path', title: pathText }, pathText) : null,
        open
          ? h('pre', { className: 'CTX_pre' }, content || t('none'))
          : h('div', { className: 'CTX_preview' }, previewText(content)),
        h('div', { className: 'CTX_itemActions' },
          h('button', { type: 'button', className: 'CTX_btn CTX_btnSmall', onClick: () => setOpen(value => !value) },
            open ? t('collapse') : t('expand'),
          ),
        ),
        open && explain !== undefined && explain !== null
          ? h('details', { className: 'CTX_details' },
            h('summary', null, t('explain')),
            h('pre', { className: 'CTX_json' }, toText(explain)),
          )
          : null,
      )
    }

    function SearchTab({ t, version, stats }) {
      const [mode, setMode] = useState('search')
      const [query, setQuery] = useState('')
      const [kind, setKind] = useState('')
      const [scope, setScope] = useState('')
      const [limit, setLimit] = useState('8')
      const [budget, setBudget] = useState('1200')
      const [result, setResult] = useState(null)
      const [status, setStatus] = useState('idle')
      const [error, setError] = useState('')
      const seqRef = useRef(0)
      const lastRef = useRef(null)

      const run = useCallback(async (req) => {
        const seq = ++seqRef.current
        setStatus('loading')
        setError('')
        try {
          let data
          if (req.mode === 'search') {
            data = await rpc('POST', '/v1/search', null, {
              query: req.query,
              kind: req.kind || undefined,
              scope: req.scope || undefined,
              limit: req.limit,
            })
          } else {
            data = await rpc('POST', '/v1/assemble', null, {
              query: req.query,
              kind: req.kind || undefined,
              scope: req.scope || undefined,
              budget: req.budget,
              format: 'json',
            })
          }
          if (seqRef.current !== seq) return
          setResult(data)
          setStatus('done')
        } catch (err) {
          if (err && err.name === 'AbortError') return
          if (seqRef.current !== seq) return
          setError(messageOf(err))
          setStatus('error')
        }
      }, [])

      useEffect(() => {
        if (lastRef.current) run(lastRef.current)
      }, [version, run])

      const switchMode = (next) => {
        if (next === mode) return
        setMode(next)
        setResult(null)
        setStatus('idle')
        setError('')
        lastRef.current = null
      }

      const submit = (event) => {
        event.preventDefault()
        const text = query.trim()
        if (!text) return
        const req = {
          mode,
          query: text,
          kind,
          scope,
          limit: intOr(limit, 8, 1, 200),
          budget: intOr(budget, 1200, 1, 1000000),
        }
        lastRef.current = req
        run(req)
      }

      const counts = stats && stats.by_kind ? stats.by_kind : {}
      const kindOptions = Array.from(new Set([...KNOWN_KINDS, ...Object.keys(counts)]))
      const scopeOptions = KNOWN_SCOPES
      const submitting = status === 'loading'

      let resultNode = null
      if (status === 'loading') {
        resultNode = h(Loading, { text: t('loading') })
      } else if (status === 'error') {
        resultNode = h(Alert, { tone: 'error' }, t('loadFailed', { msg: error }))
      } else if (result) {
        if (mode === 'search') {
          const hits = Array.isArray(result.hits) ? result.hits : []
          resultNode = h(Card, {
            title: t('resultsTitle'),
            actions: h('span', { className: 'CTX_cardMeta' }, t('resultCount', { n: fmtNum(hits.length) })),
          },
            hits.length
              ? h('div', { className: 'CTX_stack' },
                hits.map((hit, index) => h(HitCard, { key: hit.id || String(index), hit, t })),
              )
              : h(Empty, { text: t('searchEmpty') }),
          )
        } else {
          const chunks = Array.isArray(result.chunks) ? result.chunks : []
          const warnings = Array.isArray(result.warnings) ? result.warnings : []
          const violations = Array.isArray(result.violations) ? result.violations : []
          const droppedCount = Array.isArray(result.dropped)
            ? result.dropped.length
            : (Number(result.dropped) || 0)
          resultNode = h('div', { className: 'CTX_stack' },
            h(Card, {
              title: t('assembleTitle'),
              actions: h('span', { className: 'CTX_cardMeta' },
                t('assembleSummary', {
                  used: fmtNum(result.used_tokens),
                  budget: fmtNum(result.budget_tokens),
                  chunks: fmtNum(chunks.length),
                }),
              ),
            },
              result.truncated ? h(Alert, { tone: 'warn' }, t('truncated')) : null,
              droppedCount > 0 ? h(Alert, { tone: 'warn' }, t('dropped', { n: fmtNum(droppedCount) })) : null,
              warnings.map((item, index) => h(Alert, { key: 'warn-' + index, tone: 'warn' }, toText(item))),
              violations.length
                ? h('details', { className: 'CTX_details' },
                  h('summary', null, t('violationSummary', { n: fmtNum(violations.length) })),
                  h('div', { className: 'CTX_stack', style: { marginTop: '4px' } },
                    violations.map((item, index) => h(Alert, { key: 'violation-' + index, tone: 'error' }, toText(item))),
                  ),
                )
                : null,
              h('div', { className: 'CTX_cardTitle', style: { marginTop: '4px' } }, t('packedText')),
              result.text
                ? h('pre', { className: 'CTX_pre', style: { marginTop: '6px' } }, result.text)
                : h(Empty, { text: t('none') }),
            ),
            h(Card, {
              title: t('assembledChunks'),
              actions: h('span', { className: 'CTX_cardMeta' }, fmtNum(chunks.length)),
            },
              chunks.length
                ? h('div', { className: 'CTX_stack' },
                  chunks.map((chunk, index) => h(HitCard, { key: chunk.id || String(index), hit: chunk, t })),
                )
                : h(Empty, { text: t('none') }),
            ),
          )
        }
      } else {
        resultNode = h(Empty, { text: t(mode === 'search' ? 'noSearch' : 'noAssemble') })
      }

      return h('div', { className: 'CTX_stack' },
        h('form', { className: 'CTX_form', onSubmit: submit },
          h(BranchSelect, {
            value: mode,
            onChange: switchMode,
            options: [
              { value: 'search', label: t('searchMode') },
              { value: 'assemble', label: t('assembleMode') },
            ],
          }),
          h(Field, { label: t('queryLabel') },
            h('input', {
              className: 'CTX_input',
              type: 'search',
              value: query,
              placeholder: t('queryPlaceholder'),
              onChange: event => setQuery(event.target.value),
            }),
          ),
          h('div', { className: 'CTX_formGrid' },
            h(Field, { label: t('fieldKind') },
              h('select', { className: 'CTX_select', value: kind, onChange: event => setKind(event.target.value) },
                h('option', { value: '' }, t('allKinds')),
                kindOptions.map(key => h('option', { key, value: key },
                  counts && Object.prototype.hasOwnProperty.call(counts, key)
                    ? kindLabel(key, t) + ' (' + fmtNum(counts[key]) + ')'
                    : kindLabel(key, t),
                )),
              ),
            ),
            h(Field, { label: t('fieldScope') },
              h('select', { className: 'CTX_select', value: scope, onChange: event => setScope(event.target.value) },
                h('option', { value: '' }, t('allScopes')),
                scopeOptions.map(key => h('option', { key, value: key }, scopeLabel(key, t))),
              ),
            ),
            mode === 'search'
              ? h(Field, { label: t('fieldLimit') },
                h('input', {
                  className: 'CTX_input',
                  type: 'number',
                  min: 1,
                  max: 200,
                  value: limit,
                  onChange: event => setLimit(event.target.value),
                }),
              )
              : h(Field, { label: t('fieldBudget') },
                h('input', {
                  className: 'CTX_input',
                  type: 'number',
                  min: 1,
                  max: 1000000,
                  value: budget,
                  onChange: event => setBudget(event.target.value),
                }),
              ),
          ),
          h('div', { className: 'CTX_formActions' },
            h('button', {
              type: 'submit',
              className: 'CTX_btn CTX_btnPrimary',
              disabled: !query.trim() || submitting,
            }, mode === 'search' ? t('searchSubmit') : t('assembleSubmit')),
          ),
        ),
        resultNode,
      )
    }

    function ChunkDetail({ id, t, version, onBack }) {
      const state = useAsync(
        signal => rpc('GET', '/v1/chunks/' + encodeURIComponent(id), null, null, signal),
        String(version) + '|' + id,
      )
      const chunk = state.data
      const bar = h('div', { className: 'CTX_detailBar' },
        h('button', { type: 'button', className: 'CTX_btn CTX_btnSmall', onClick: onBack }, '← ' + t('back')),
        h('span', { className: 'CTX_mono CTX_idShort', title: id }, id),
      )

      if (!chunk) {
        return h('div', { className: 'CTX_stack' },
          bar,
          state.error ? h(Alert, { tone: 'error' }, t('loadFailed', { msg: state.error })) : h(Loading, { text: t('loading') }),
        )
      }

      const prov = chunk.provenance || {}
      const tags = Array.isArray(chunk.tags) ? chunk.tags : []
      const hasMeta = chunk.metadata && typeof chunk.metadata === 'object' && Object.keys(chunk.metadata).length > 0

      return h('div', { className: 'CTX_stack' },
        bar,
        state.error ? h(Alert, { tone: 'error' }, t('loadFailed', { msg: state.error })) : null,
        h('div', { className: 'CTX_detailHead' },
          h('div', { className: 'CTX_detailTitle' }, chunk.title || t('untitled')),
          h('div', { className: 'CTX_badges' },
            h('span', { className: 'CTX_badge ' + kindTone(chunk.kind) }, kindLabel(chunk.kind, t)),
            h('span', { className: 'CTX_badge' }, scopeLabel(chunk.scope, t)),
            h('span', { className: 'CTX_badge', title: t('tokenEstimateLabel') }, t('tokenCount', { n: fmtNum(chunk.token_estimate) })),
          ),
        ),
        h('div', { className: 'CTX_stack' },
          h(Card, { title: t('contentSection') },
            h('pre', { className: 'CTX_pre' }, chunk.content || ''),
          ),
          h(Card, { title: t('provenanceTitle') },
            h('div', { className: 'CTX_kv' },
              h(KV, { label: t('sourceLabel') }, prov.source || '—'),
              h(KV, { label: t('pathLabel') }, h('span', { className: 'CTX_path' }, prov.path || '—')),
              h(KV, { label: t('locatorLabel') }, prov.locator || '—'),
              h(KV, { label: t('createdAt') }, fmtTime(prov.mtime)),
            ),
          ),
          h(Card, { title: t('metadataLabel') },
            h('div', { className: 'CTX_kv' },
              h(KV, { label: t('priorityLabel') }, chunk.priority !== undefined && chunk.priority !== null ? String(chunk.priority) : '—'),
              h(KV, { label: t('fidelityLabel') }, chunk.fidelity ? String(chunk.fidelity) : '—'),
              h(KV, { label: t('groupIdLabel') }, chunk.group_id || '—'),
              h(KV, { label: t('tagsLabel') }, tags.length ? h(Chips, { items: tags }) : t('none')),
              h(KV, { label: t('createdAt') }, fmtTime(chunk.created_at)),
              h(KV, { label: t('updatedAt') }, fmtTime(chunk.updated_at)),
              h(KV, { label: t('idLabel') }, h('span', { className: 'CTX_mono' }, chunk.id)),
            ),
            hasMeta ? h('pre', { className: 'CTX_json' }, toText(chunk.metadata)) : null,
          ),
        ),
      )
    }

    function ChunksTab({ t, version }) {
      const [qInput, setQInput] = useState('')
      const [query, setQuery] = useState('')
      const [kind, setKind] = useState('')
      const [scope, setScope] = useState('')
      const [page, setPage] = useState(1)
      const [selected, setSelected] = useState(null)
      const state = useAsync(
        signal => rpc('GET', '/v1/chunks', {
          q: query || undefined,
          kind: kind || undefined,
          scope: scope || undefined,
          page,
          page_size: 30,
        }, null, signal),
        String(version) + '|' + query + '|' + kind + '|' + scope + '|' + page,
      )
      const data = state.data

      useEffect(() => {
        if (data && data.pages > 0 && page > data.pages) setPage(data.pages)
      }, [data, page])

      if (selected) {
        return h(ChunkDetail, { id: selected, t, version, onBack: () => setSelected(null) })
      }

      const items = data && Array.isArray(data.chunks) ? data.chunks : []
      const kindCounts = data && data.kind_counts ? data.kind_counts : {}
      const scopeCounts = data && data.scope_counts ? data.scope_counts : {}
      const kindOptions = Array.from(new Set([...KNOWN_KINDS, ...Object.keys(kindCounts)]))
      const scopeOptions = Array.from(new Set([...KNOWN_SCOPES, ...Object.keys(scopeCounts)]))

      const submit = (event) => {
        event.preventDefault()
        setQuery(qInput.trim())
        setPage(1)
      }

      const clear = () => {
        setQInput('')
        setQuery('')
        setKind('')
        setScope('')
        setPage(1)
      }

      const pagination = data && data.pages > 1
        ? h('div', { className: 'CTX_pager' },
          h('button', {
            type: 'button',
            className: 'CTX_btn CTX_btnSmall',
            disabled: page <= 1,
            onClick: () => setPage(value => Math.max(1, value - 1)),
          }, t('prev')),
          h('span', { className: 'CTX_pageInfo' }, t('pageInfo', { page: fmtNum(page), pages: fmtNum(data.pages) })),
          h('button', {
            type: 'button',
            className: 'CTX_btn CTX_btnSmall',
            disabled: page >= data.pages,
            onClick: () => setPage(value => Math.min(data.pages, value + 1)),
          }, t('next')),
        )
        : null

      return h('div', { className: 'CTX_stack' },
        h('form', { className: 'CTX_form', onSubmit: submit },
          h(Field, { label: t('queryLabel') },
            h('input', {
              className: 'CTX_input',
              type: 'search',
              value: qInput,
              placeholder: t('chunksFilterPlaceholder'),
              onChange: event => setQInput(event.target.value),
            }),
          ),
          h('div', { className: 'CTX_formGrid' },
            h(Field, { label: t('fieldKind') },
              h('select', {
                className: 'CTX_select',
                value: kind,
                onChange: (event) => {
                  setKind(event.target.value)
                  setPage(1)
                },
              },
                h('option', { value: '' }, t('allKinds')),
                kindOptions.map(key => h('option', { key, value: key },
                  Object.prototype.hasOwnProperty.call(kindCounts, key)
                    ? kindLabel(key, t) + ' (' + fmtNum(kindCounts[key]) + ')'
                    : kindLabel(key, t),
                )),
              ),
            ),
            h(Field, { label: t('fieldScope') },
              h('select', {
                className: 'CTX_select',
                value: scope,
                onChange: (event) => {
                  setScope(event.target.value)
                  setPage(1)
                },
              },
                h('option', { value: '' }, t('allScopes')),
                scopeOptions.map(key => h('option', { key, value: key },
                  Object.prototype.hasOwnProperty.call(scopeCounts, key)
                    ? scopeLabel(key, t) + ' (' + fmtNum(scopeCounts[key]) + ')'
                    : scopeLabel(key, t),
                )),
              ),
            ),
          ),
          h('div', { className: 'CTX_formActions' },
            h('button', { type: 'submit', className: 'CTX_btn CTX_btnPrimary' }, t('filter')),
            (qInput || query || kind || scope)
              ? h('button', { type: 'button', className: 'CTX_btn', onClick: clear }, t('clear'))
              : null,
          ),
        ),
        h('div', { className: 'CTX_toolbar' },
          h('span', { className: 'CTX_toolbarInfo' },
            data ? t('totalChunks', { n: fmtNum(data.total) }) : t('loading'),
          ),
          state.status === 'loading' && data ? h(Loading, { text: t('loading') }) : null,
        ),
        state.error ? h(Alert, { tone: 'error' }, t('loadFailed', { msg: state.error })) : null,
        !data && state.status === 'loading' ? h(Loading, { text: t('loading') }) : null,
        data && items.length === 0 ? h(Empty, { text: t('noChunks') }) : null,
        items.length
          ? h('div', { className: 'CTX_stack' },
            items.map(chunk => h('div', {
              key: chunk.id,
              className: 'CTX_item CTX_clickable',
              ...clickProps(() => setSelected(chunk.id)),
            },
              h('div', { className: 'CTX_itemTop' },
                h('span', { className: 'CTX_itemTopMain' },
                  h('span', { className: 'CTX_badge ' + kindTone(chunk.kind) }, kindLabel(chunk.kind, t)),
                  chunk.scope ? h('span', { className: 'CTX_badge' }, scopeLabel(chunk.scope, t)) : null,
                  h('span', { className: 'CTX_badge', title: t('tokenEstimateLabel') }, t('tokenCount', { n: fmtNum(chunk.token_estimate) })),
                ),
                h('span', { className: 'CTX_score' }, fmtShortTime(chunk.updated_at || chunk.created_at)),
              ),
              h('div', { className: 'CTX_itemTitle' }, chunk.title || t('untitled')),
              provenanceText(chunk) ? h('div', { className: 'CTX_path' }, provenanceText(chunk)) : null,
              h('div', { className: 'CTX_preview' }, previewText(chunk.preview || '', 220)),
            )),
          )
          : null,
        pagination,
      )
    }

    function ArchiveDetail({ id, t, version, onBack }) {
      const state = useAsync(
        signal => rpc('GET', '/v1/archive/' + encodeURIComponent(id), null, null, signal),
        String(version) + '|' + id,
      )
      const entry = state.data ? state.data.entry : null
      const text = state.data && typeof state.data.text === 'string' ? state.data.text : ''
      const bar = h('div', { className: 'CTX_detailBar' },
        h('button', { type: 'button', className: 'CTX_btn CTX_btnSmall', onClick: onBack }, '← ' + t('back')),
        h('span', { className: 'CTX_mono CTX_idShort', title: id }, id),
      )

      if (!entry) {
        return h('div', { className: 'CTX_stack' },
          bar,
          state.error ? h(Alert, { tone: 'error' }, t('loadFailed', { msg: state.error })) : h(Loading, { text: t('loading') }),
        )
      }

      const tags = Array.isArray(entry.tags) ? entry.tags : []

      return h('div', { className: 'CTX_stack' },
        bar,
        state.error ? h(Alert, { tone: 'error' }, t('loadFailed', { msg: state.error })) : null,
        h('div', { className: 'CTX_detailHead' },
          h('div', { className: 'CTX_detailTitle' }, entry.query || t('archiveUntitled')),
        ),
        h('div', { className: 'CTX_stack' },
          h(Card, { title: t('archiveMeta') },
            h('div', { className: 'CTX_kv' },
              h(KV, { label: t('idLabel') }, h('span', { className: 'CTX_mono' }, entry.id)),
              h(KV, { label: t('createdAt') }, fmtTime(entry.created)),
              h(KV, { label: t('archiveSourceTokens') }, fmtNum(entry.source_tokens)),
              h(KV, { label: t('archiveCompressedTokens') }, fmtNum(entry.compressed_tokens)),
              h(KV, { label: t('archiveRatio') }, fmtRatio(entry.source_tokens, entry.compressed_tokens)),
              h(KV, { label: t('archiveModel') }, entry.model || '—'),
              h(KV, { label: t('queryLabel') }, entry.query || '—'),
              h(KV, { label: t('tagsLabel') }, tags.length ? h(Chips, { items: tags }) : t('none')),
              h(KV, { label: t('pathLabel') }, h('span', { className: 'CTX_path' }, entry.path || '—')),
            ),
          ),
          h(Card, { title: t('archiveRestored') },
            text ? h('pre', { className: 'CTX_pre' }, text) : h(Empty, { text: t('none') }),
          ),
        ),
      )
    }

    function ArchiveTab({ t, version }) {
      const [qInput, setQInput] = useState('')
      const [query, setQuery] = useState('')
      const [nonce, setNonce] = useState(0)
      const [selected, setSelected] = useState(null)
      const state = useAsync(
        signal => rpc('GET', '/v1/archive', { q: query || undefined, limit: 20 }, null, signal),
        String(version) + '|' + query + '|' + nonce,
      )
      const data = state.data

      if (selected) {
        return h(ArchiveDetail, { id: selected, t, version, onBack: () => setSelected(null) })
      }

      const stats = data && data.stats ? data.stats : null
      const entries = data && Array.isArray(data.entries) ? data.entries : []

      const submit = (event) => {
        event.preventDefault()
        setQuery(qInput.trim())
        setNonce(value => value + 1)
      }

      const clear = () => {
        setQInput('')
        setQuery('')
        setNonce(value => value + 1)
      }

      const metrics = stats
        ? h('div', { className: 'CTX_metrics' },
          h(Metric, { label: t('archiveEntries'), value: fmtNum(stats.entries) }),
          h(Metric, { label: t('archiveSourceTokens'), value: fmtNum(stats.source_tokens) }),
          h(Metric, { label: t('archiveCompressedTokens'), value: fmtNum(stats.compressed_tokens) }),
          h(Metric, { label: t('archiveRatio'), value: fmtRatio(stats.source_tokens, stats.compressed_tokens) }),
          h(Metric, { label: t('archiveBytes'), value: fmtBytes(stats.bytes) }),
        )
        : null

      return h('div', { className: 'CTX_stack' },
        metrics,
        h('form', { className: 'CTX_form', onSubmit: submit },
          h(Field, { label: t('queryLabel') },
            h('input', {
              className: 'CTX_input',
              type: 'search',
              value: qInput,
              placeholder: t('archiveSearchPlaceholder'),
              onChange: event => setQInput(event.target.value),
            }),
          ),
          h('div', { className: 'CTX_formActions' },
            h('button', { type: 'submit', className: 'CTX_btn CTX_btnPrimary' }, t('searchSubmit')),
            (qInput || query)
              ? h('button', { type: 'button', className: 'CTX_btn', onClick: clear }, t('clear'))
              : null,
          ),
        ),
        state.error ? h(Alert, { tone: 'error' }, t('loadFailed', { msg: state.error })) : null,
        state.status === 'loading' && data ? h(Loading, { text: t('loading') }) : null,
        !data && state.status === 'loading' ? h(Loading, { text: t('loading') }) : null,
        data
          ? h(Card, {
            title: data.query ? t('archiveSearchResults') : t('archiveEntries'),
            actions: h('span', { className: 'CTX_cardMeta' }, t('resultCount', { n: fmtNum(entries.length) })),
          },
            data.query ? h('div', { className: 'CTX_muted' }, t('archiveSearchFor', { q: data.query })) : null,
            entries.length
              ? h('div', { className: 'CTX_stack' },
                entries.map(entry => h('div', {
                  key: entry.id,
                  className: 'CTX_item CTX_clickable',
                  ...clickProps(() => setSelected(entry.id)),
                },
                  h('div', { className: 'CTX_itemTop' },
                    h('span', { className: 'CTX_itemTopMain' },
                      h('span', { className: 'CTX_mono CTX_idShort', title: entry.id }, shortId(entry.id)),
                      entry.score !== undefined && entry.score !== null
                        ? h('span', { className: 'CTX_badge' }, t('archiveScore', { score: fmtScore(entry.score) }))
                        : null,
                    ),
                    h('span', { className: 'CTX_score' }, fmtShortTime(entry.created)),
                  ),
                  h('div', { className: 'CTX_itemTitle' }, entry.query || t('archiveUntitled')),
                  entry.text ? h('div', { className: 'CTX_preview' }, previewText(entry.text, 200)) : null,
                  h('div', { className: 'CTX_meta' },
                    t('archiveEntryMeta', {
                      src: fmtNum(entry.source_tokens),
                      dst: fmtNum(entry.compressed_tokens),
                      ratio: fmtRatio(entry.source_tokens, entry.compressed_tokens),
                    }),
                  ),
                )),
              )
              : h(Empty, { text: data.query ? t('archiveSearchEmpty') : t('archiveListEmpty') }),
          )
          : null,
      )
    }

    function CacheTab({ t, version }) {
      const [days, setDays] = useState(14)
      const state = useAsync(
        signal => rpc('GET', '/v1/cache', { days, limit: 10 }, null, signal),
        String(version) + '|' + days,
      )
      const data = state.data
      const sessions = data && Array.isArray(data.top_sessions) ? data.top_sessions : []

      const content = data
        ? h('div', { className: 'CTX_stack' },
          h('div', { className: 'CTX_metrics' },
            h(Metric, { label: t('cacheHitRate'), value: fmtPct(data.hit_rate), title: t('cacheDescription') }),
            h(Metric, { label: t('cacheRequests'), value: fmtNum(data.requests) }),
            h(Metric, { label: t('cacheSessions'), value: fmtNum(data.sessions) }),
            h(Metric, { label: t('cachePrefixBreaks'), value: fmtNum(data.prefix_breaks) }),
            h(Metric, { label: t('cacheReadTokens'), value: fmtNum(data.cache_read_tokens) }),
            h(Metric, { label: t('cacheBilledTokens'), value: fmtNum(data.billed_prompt_tokens) }),
          ),
          data.cached && Number.isFinite(Number(data.age_seconds))
            ? h('div', { className: 'CTX_muted' }, t('cacheCachedAt', { age: Math.max(0, Math.round(Number(data.age_seconds))) }))
            : null,
          h(Card, {
            title: t('cacheTopSessions'),
            actions: h('span', { className: 'CTX_cardMeta' }, fmtNum(sessions.length)),
          },
            sessions.length
              ? h('div', { className: 'CTX_cacheList' },
                sessions.map((session, index) => {
                  const rate = Math.max(0, Math.min(100, (Number(session.hit_rate) || 0) * 100))
                  return h('div', { className: 'CTX_cacheRow', key: session.session || String(index) },
                    h('div', { className: 'CTX_cacheRowHead' },
                      h('span', { className: 'CTX_cacheSess', title: session.session || '' }, session.session || '—'),
                      h('span', { className: 'CTX_cacheRate' }, fmtPct(session.hit_rate)),
                    ),
                    h('span', { className: 'CTX_barTrack CTX_barTrackFlat' },
                      h('span', { className: 'CTX_barFill', style: { width: rate + '%', background: 'var(--dsw-alias-brand-primary)' } }),
                    ),
                    h('div', { className: 'CTX_cacheRowMeta' },
                      t('cacheRowMeta', {
                        requests: fmtNum(session.requests),
                        last: fmtPct(session.last_hit_rate),
                        breaks: fmtNum(session.prefix_breaks),
                      }),
                    ),
                  )
                }),
              )
              : h(Empty, { text: t('cacheNoSessions') }),
          ),
        )
        : null

      return h('div', { className: 'CTX_stack' },
        h('div', { className: 'CTX_controlRow' },
          h('span', { className: 'CTX_fieldLabel' }, t('cacheDaysLabel')),
          h(BranchSelect, {
            value: days,
            onChange: setDays,
            options: [7, 14, 30, 90].map(value => ({ value, label: t('cacheDaysValue', { n: value }) })),
          }),
        ),
        h('div', { className: 'CTX_muted' }, t('cacheDescription')),
        state.error ? h(Alert, { tone: 'error' }, t('loadFailed', { msg: state.error })) : null,
        !data && state.status === 'loading' ? h(Loading, { text: t('loading') }) : null,
        !data && state.status === 'loading' ? h('div', { className: 'CTX_muted' }, t('cacheFirstNote')) : null,
        data && state.status === 'loading' ? h(Loading, { text: t('loading') }) : null,
        content,
      )
    }

    function Dashboard({ t, surface }) {
      const [version, setVersion] = useState(0)
      const [tab, setTab] = useState('overview')
      const [visited, setVisited] = useState({ overview: true })
      const [reindexing, setReindexing] = useState(false)
      const [notice, setNotice] = useState(null)
      const statsState = useAsync(signal => rpc('GET', '/v1/stats', null, null, signal), version)
      const stats = statsState.data

      const selectTab = (next) => {
        setTab(next)
        setVisited(prev => (prev[next] ? prev : { ...prev, [next]: true }))
      }

      const refresh = () => {
        setNotice(null)
        setVersion(value => value + 1)
      }

      const reindex = async () => {
        if (reindexing) return
        setReindexing(true)
        setNotice(null)
        try {
          const data = await rpc('POST', '/v1/reindex', null, {})
          const chunks = data && data.chunks !== undefined ? data.chunks : (stats ? stats.chunks : 0)
          setNotice({ tone: 'success', text: t('reindexOk', { chunks: fmtNum(chunks) }) })
          setVersion(value => value + 1)
        } catch (err) {
          setNotice({ tone: 'error', text: messageOf(err) })
        } finally {
          setReindexing(false)
        }
      }

      const dotClass = statsState.status === 'error'
        ? 'CTX_dot CTX_dotBad'
        : statsState.status === 'loading' ? 'CTX_dot CTX_dotBusy' : 'CTX_dot CTX_dotOk'
      const subText = stats
        ? t('countSummary', { chunks: fmtNum(stats.chunks), tokens: fmtNum(stats.total_tokens) })
        : statsState.status === 'error' ? t('statusErr') : t('loading')
      const dotTitle = statsState.status === 'error'
        ? t('statusErr')
        : statsState.status === 'loading' ? t('loading') : t('statusOk')

      const tabs = [
        { id: 'overview', label: t('tabOverview') },
        { id: 'search', label: t('tabSearch') },
        { id: 'chunks', label: t('tabChunks') },
        { id: 'archive', label: t('tabArchive') },
        { id: 'cache', label: t('tabCache') },
      ]

      const renderPanel = (id) => {
        if (id === 'overview') return h(Overview, { stats, loading: statsState.status === 'loading', t })
        if (id === 'search') return h(SearchTab, { t, version, stats })
        if (id === 'chunks') return h(ChunksTab, { t, version })
        if (id === 'archive') return h(ArchiveTab, { t, version })
        return h(CacheTab, { t, version })
      }

      return h('div', {
        className: 'CTX_root ' + (surface === 'sidebar' ? 'CTX_compact CTX_rootSidebar' : 'CTX_rootSettings'),
      },
        h('div', { className: 'CTX_header' },
          h('div', { className: 'CTX_headerMain' },
            h('span', { className: 'CTX_logo' }, h(DatabaseIcon, { size: surface === 'sidebar' ? 14 : 16 })),
            h('div', { className: 'CTX_titles' },
              h('div', { className: 'CTX_title' }, t('title')),
              h('div', { className: 'CTX_sub' },
                h('span', { className: dotClass, title: dotTitle, 'aria-hidden': true }),
                h('span', { className: 'CTX_subText' }, subText),
              ),
            ),
          ),
          h('div', { className: 'CTX_actions' },
            h('button', { type: 'button', className: 'CTX_btn', onClick: refresh, disabled: reindexing }, t('refresh')),
            h('button', { type: 'button', className: 'CTX_btn CTX_btnPrimary', onClick: reindex, disabled: reindexing },
              reindexing ? t('reindexing') : t('reindex'),
            ),
          ),
        ),
        notice ? h('div', { className: 'CTX_notice' }, h(Alert, { tone: notice.tone }, notice.text)) : null,
        statsState.error
          ? h('div', { className: 'CTX_notice' }, h(Alert, { tone: 'error' }, t('loadFailed', { msg: statsState.error })))
          : null,
        h('div', { className: 'CTX_tabs', role: 'tablist', 'aria-label': t('title') },
          tabs.map(item => h('button', {
            key: item.id,
            type: 'button',
            role: 'tab',
            'aria-selected': tab === item.id,
            className: 'CTX_tab' + (tab === item.id ? ' CTX_tabOn' : ''),
            onClick: () => selectTab(item.id),
          }, item.label)),
        ),
        h('div', { className: 'CTX_panels' },
          tabs.filter(item => visited[item.id]).map(item => h('div', {
            key: item.id,
            className: 'CTX_tabPanel',
            hidden: tab !== item.id,
          }, renderPanel(item.id))),
        ),
      )
    }

    function SidebarPane(props) {
      return h('div', { className: 'CTX_pane' },
        h(Dashboard, { t: props.t, surface: 'sidebar' }),
      )
    }

    function SettingsSection(props) {
      return h(Dashboard, { t: props.t, surface: 'settings' })
    }

    function DockButton(props) {
      return h('div', { className: 'CTX_dockWrap' },
        h('button', {
          type: 'button',
          className: 'CTX_dock',
          onClick: props.onOpen,
          title: props.t('dockHint'),
        },
          h(DatabaseIcon, { size: 13 }),
          h('span', null, props.t('dock')),
        ),
      )
    }

    return {
      inject: ['slots', 'locale', 'sidebarRight', 'sidebarRightTabs'],
      apply(ctx) {
        ctx.effect(() => ctx.locale.register(NS, { zh, en }), 'context-engine-panel: locale')
        ctx.effect(() => {
          if (typeof document === 'undefined') return () => {}
          const tag = document.createElement('style')
          tag.dataset.plugin = PKG
          tag.dataset.pluginCss = PKG + '/client.css'
          tag.textContent = CSS
          document.head.appendChild(tag)
          return () => tag.remove()
        }, 'context-engine-panel: styles')
        const t = ctx.locale.bind(NS)

        const openSidebar = () => {
          const sidebar = ctx.sidebarRight
          if (!sidebar || typeof sidebar.openTab !== 'function') return
          try {
            sidebar.openTab(KIND, { revealIfOpened: true })
          } catch (err) {
            /* The sidebar may be unavailable before a session exists. */
          }
        }

        ctx.effect(
          () =>
            ctx.sidebarRightTabs.register({
              id: ID,
              kind: KIND,
              multiple: false,
              priority: 'extension',
              title: () => t('paneTitle'),
              guide: [{
                id: 'context-engine-guide',
                order: 42,
                title: () => t('guideTitle'),
                description: () => t('guideDesc'),
              }],
            }),
          'context-engine-panel: tab-type',
        )

        ctx.effect(
          () =>
            ctx.slots.inject('sidebar.right.pane.tab', () =>
              ctx.slots.register(
                { name: 'sidebar.right.pane.tab', key: ID, locale: NS },
                props => h(SidebarPane, { ...props, t }),
              ),
            ),
          'context-engine-panel: tab-body',
        )

        ctx.effect(
          () =>
            ctx.slots.inject('sidebar.right.pane.tab.title', () =>
              ctx.slots.register(
                { name: 'sidebar.right.pane.tab.title', key: ID, locale: NS },
                () => h('span', null, t('paneTitle')),
              ),
            ),
          'context-engine-panel: tab-title',
        )

        ctx.effect(
          () =>
            ctx.slots.inject('settings.section', () =>
              ctx.slots.register(
                {
                  name: 'settings.section',
                  id: 'context-engine',
                  order: 20,
                  label: () => t('nav'),
                  locale: NS,
                },
                props => h(SettingsSection, { ...props, t }),
              ),
            ),
          'context-engine-panel: settings-section',
        )

        ctx.effect(
          () =>
            ctx.slots.inject('settings.section.icon', () =>
              ctx.slots.register(
                { name: 'settings.section.icon', id: 'context-engine', locale: NS },
                props => h(DatabaseIcon, { size: props.size || 16, active: props.active }),
              ),
            ),
          'context-engine-panel: settings-icon',
        )

        ctx.effect(
          () =>
            ctx.slots.inject('conversation.composer.dock', () =>
              ctx.slots.register(
                { name: 'conversation.composer.dock', id: ID, order: 30, locale: NS },
                props => h(DockButton, { ...props, t, onOpen: openSidebar }),
              ),
            ),
          'context-engine-panel: dock',
        )
      },
    }
  },
})
