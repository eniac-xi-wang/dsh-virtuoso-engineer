; Positional records cross the RAMIC %L channel. Python names the JSON fields.
procedure(vhLibs()
  foreach(mapcar lib ddGetLibList()
    list(lib~>name car(errset(techGetTechLibName(lib) nil))))
)

procedure(vhCells(lib)
  let((obj)
    obj = ddGetObj(lib)
    unless(obj error("Unknown library %s" lib))
    foreach(mapcar cell obj~>cells list(cell~>name cell~>views~>name))
  )
)

procedure(vhOpenRead(lib cell view)
  let((cv)
    when(ddGetObj(lib cell view)
      cv = dbOpenCellViewByType(lib cell view "" "r"))
    unless(cv error("Cannot open %s/%s/%s for reading" lib cell view))
    cv
  )
)

procedure(vhCell(lib cell view geo)
  let((cv)
    cv = vhOpenRead(lib cell view)
    unwindProtect(
      list(
        foreach(mapcar inst cv~>instances
          list(inst~>name inst~>libName inst~>cellName inst~>viewName
            foreach(mapcar it inst~>instTerms list(it~>name it~>net~>name))
            when(geo list(inst~>xy inst~>orient inst~>bBox))))
        foreach(mapcar term cv~>terminals
          list(term~>name term~>direction term~>net~>name length(term~>pins)
            when(geo foreach(mapcar pin term~>pins pin~>fig~>bBox))))
        foreach(mapcar net cv~>nets
          list(net~>name net~>sigType net~>numBits net~>isGlobal))
        when(geo cv~>bBox)
      )
      dbClose(cv)
    )
  )
)

procedure(vhCDF(lib cell name allParams)
  let((obj cv inst cdf)
    obj = ddGetObj(lib cell)
    unless(obj error("Unknown cell %s/%s" lib cell))
    unwindProtect(
      progn(
        if(name then
          cv = vhOpenRead(lib cell "schematic")
          inst = dbFindAnyInstByName(cv name)
          unless(inst error("Unknown instance %s" name))
          cdf = cdfGetInstCDF(inst)
        else
          cdf = cdfGetCellCDF(obj)
        )
        foreach(mapcar p setof(p cdf~>parameters
            allParams || !equal(p~>value p~>defValue)
            || (p~>editable != "nil" && (p~>editable || member(p~>paramType '("string" "float" "int")))))
          list(p~>name p~>paramType p~>value p~>defValue p~>editable p~>display))
      )
      when(cv dbClose(cv))
    )
  )
)

; Keep the first domain error across cleanup, including errset in CDF callbacks.
procedure(vhRun(op args)
  let((vhIssue result)
    result = errset(apply(op args) t)
    if(result then list("ok" car(result))
      else or(vhIssue list("E_SKILL" sprintf(nil "%L" errset.errset))))
  )
)

procedure(vhFail(code message)
  vhIssue = list(code message)
  error("%s" message)
)

; XStream runs outside the CIW. Resolve the session's library file, including
; a forced Scratch cds.lib, and track the OA masters it actually translated.
procedure(vhViewPaths(refs)
  foreach(mapcar ref refs
    let((obj)
      obj = ddGetObj(car(ref) cadr(ref) caddr(ref) "*")
      when(obj obj~>readPath)))
)

procedure(vhLayoutSource(ref)
  let((file cds tech map)
    file = car(vhViewPaths(list(ref)))
    unless(file vhFail("E_RENDER" sprintf(nil "Missing OA view %L" ref)))
    cds = ddGetForcedLib()
    when(!cds || cds == "" cds = ddGetStartup("cds.lib"))
    unless(cds vhFail("E_RENDER" "Cannot locate cds.lib for strmout"))
    tech = techGetTechLibName(ddGetObj(car(ref)))
    when(tech && ddGetObj(tech)
      map = strcat(ddGetObj(tech)~>readPath "/" tech ".layermap"))
    list(file cds when(map && isFile(map) map))
  )
)

procedure(vhUseLib(path)
  unless(ddSetForcedLib(path) && ddUpdateLibList() && ddGetForcedLib() == path
    vhFail("E_SANDBOX" "Cannot switch session cds.lib"))
  t
)

procedure(vhCopy(cv lib cell view overwrite @optional installing)
  let((copy)
    copy = dbCopyCellView(cv lib cell view nil nil overwrite)
    unless(copy vhFail("E_SANDBOX" sprintf(nil "Cannot copy to %s/%s/%s" lib cell view)))
    when(installing vhWritten = t)
    unwindProtect(copy~>fileName
      unless(dbClose(copy) vhFail("E_SANDBOX" "Cannot close copied view")))
  )
)

procedure(vhFork(src only dst root)
  let((lib tech original file port scratch cells master cv views done)
    lib = ddGetObj(src)
    unless(lib && !ddGetObj(dst) vhFail("E_SANDBOX" "Missing source or existing Scratch library"))
    tech = techGetTechLibName(lib)
    original = ddGetStartup("cds.lib")
    file = strcat(root "/cds.lib")
    port = outfile(file)
    unwindProtect(when(original fprintf(port "INCLUDE %s\n" original)) close(port))
    unwindProtect(
      progn(
        vhUseLib(file)
        cells = if(only then list(ddGetObj(src only)) else ddGetObj(src)~>cells)
        unless(car(cells) vhFail("E_SANDBOX" "No source cells found"))
        scratch = ddCreateLib(dst strcat(root "/" dst))
        unless(scratch
          vhFail("E_SANDBOX" "Cannot create Scratch library"))
        when(tech && tech != ""
          unless(techBindTechFile(scratch tech) && techGetTechLibName(scratch) == tech
            vhFail("E_SANDBOX" "Cannot bind source technology to Scratch")))
        foreach(c cells
          foreach(v c~>views
            master = ddGetObj(src c~>name v~>name "*")
            when(master && master~>readPath && rexMatchp("\\.oa$" master~>readPath)
              cv = vhOpenRead(src c~>name v~>name)
              unwindProtect(
                views = cons(list(c~>name v~>name cv~>fileName
                  vhCopy(cv dst c~>name v~>name nil) dbGetCellViewCounter(cv)
                  vhCounter(dst c~>name v~>name)) views)
                dbClose(cv))
            )
          )
        )
        unless(views vhFail("E_SANDBOX" "No OA cellviews found"))
        done = t
        list(tech views)
      )
      unless(done vhUseLib(""))
    )
  )
)

procedure(vhReadParams(lib cell view)
  let((cv rows)
    cv = vhOpenRead(lib cell view)
    unwindProtect(
      progn(
        foreach(i cv~>instances
          foreach(p cdfGetInstCDF(i)~>parameters
            rows = cons(list(i~>name "cdf" p~>name p~>value) rows))
          foreach(p i~>prop
            rows = cons(list(i~>name "prop" p~>name p~>value) rows)))
        rows)
      dbClose(cv))
  )
)

procedure(vhConvert(p raw)
  let((kind parsed)
    kind = p~>paramType
    cond(
      (kind == "string" raw)
      (member(kind '("radio" "cyclic")) && member(raw p~>choices) raw)
      (kind == "int" && sprintf(nil "%d" atoi(raw)) == raw atoi(raw))
      (kind == "float" && numberp(parsed = car(errset(cdfParseFloatString(raw) nil)))
        float(parsed))
      (kind == "boolean" && member(lowerCase(raw) '("t" "true")) t)
      (kind == "boolean" && member(lowerCase(raw) '("nil" "false")) nil)
      (t vhFail("E_CDF_VERIFY" sprintf(nil "Invalid %L value for %s" kind p~>name)))
    )
  )
)

; Numeric equivalence helper: accepts equivalent SI strings such as "72.0u" vs "72u"
; or "0.7u" vs "700n" (relative tolerance 1e-5) as well as literal equality.
procedure(vhParseNum(val)
  let((n)
    cond(
      (numberp(val) float(val))
      (stringp(val)
        n = car(errset(cdfParseFloatString(val) nil))
        when(numberp(n) float(n)))
      (t nil))
  )
)

procedure(vhValuesMatch(a b)
  let((na nb diff scale)
    cond(
      (equal(a b) t)
      (t
        na = vhParseNum(a)
        nb = vhParseNum(b)
        if(numberp(na) && numberp(nb) then
          diff = abs(na - nb)
          scale = max(abs(na) abs(nb))
          diff <= max(1e-18 1e-5 * scale)
        else
          nil))
    )
  )
)

; CDF normalizes numeric strings on assignment, e.g. "2000" to "2K" or "72.0u" to "72u".
; Accept numerically equivalent canonical strings returned by the PDK callback.
procedure(vhAssignedValue(p requested)
  unless(vhValuesMatch(p~>value requested)
    vhFail("E_CDF_VERIFY" sprintf(nil "CDF rejected %s = %L (returned %L)"
      p~>name requested p~>value)))
  p~>value
)

; The callback expects these three dynamic bindings just as in the CDF form.
procedure(vhChange(cv name param raw)
  let((inst cellCDF instCDF saved p before value finalVal cb cdfgData cdfgForm)
    inst = dbFindAnyInstByName(cv name)
    unless(inst vhFail("E_CDF_VERIFY" strcat("Instance not found: " name)))
    instCDF = cdfGetInstCDF(inst)
    cellCDF = cdfGetCellCDF(ddGetObj(inst~>libName inst~>cellName))
    p = car(setof(x cellCDF~>parameters x~>name == param))
    unless(p && get(instCDF param)
      vhFail("E_CDF_VERIFY" sprintf(nil "Missing CDF parameter %s/%s" name param)))
    before = get(instCDF param)~>value
    value = vhConvert(p raw)
    saved = foreach(mapcar x cellCDF~>parameters list(x x~>value))
    unwindProtect(
      progn(
        foreach(x cellCDF~>parameters
          when(get(instCDF x~>name) x~>value = get(instCDF x~>name)~>value))
        p~>value = value
        value = vhAssignedValue(p value)
        cdfgData = cellCDF
        cdfgForm = cellCDF
        cb = p~>callback
        when(cb && cb != "" && !errset(evalstring(cb) nil)
          vhFail("E_CDF_VERIFY" sprintf(nil "CDF callback failed for %s/%s" name param)))
        unless(vhValuesMatch(p~>value value)
          vhFail("E_CDF_VERIFY" sprintf(nil "%s/%s requested %L, CDF returned %L"
            name param raw p~>value)))
        finalVal = p~>value
        unless(errset(cdfUpdateInstParam(inst) nil)
          vhFail("E_CDF_VERIFY" sprintf(nil "cdfUpdateInstParam failed for %s/%s: %L"
            name param errset.errset)))
      )
      foreach(pair saved car(pair)~>value = cadr(pair))
    )
    list(name param before finalVal cb && cb != "")
  )
)

; Apply a list of (param rawValue) updates on one instance, collecting ALL mismatches.
procedure(vhApplyParams(cv name pairs)
  let((errors results msg res savedIssue)
    foreach(pair pairs
      savedIssue = vhIssue
      vhIssue = nil
      res = errset(vhChange(cv name car(pair) cadr(pair)) nil)
      if(res then
        results = cons(car(res) results)
        vhIssue = savedIssue
      else
        msg = if(vhIssue then cadr(vhIssue) else sprintf(nil "%L" errset.errset))
        vhIssue = savedIssue
        errors = cons(msg errors)))
    when(errors
      vhFail("E_CDF_VERIFY"
        sprintf(nil "%d parameter error(s) on %s: %s"
          length(errors) name buildString(reverse(errors) "; "))))
    reverse(results)
  )
)

procedure(vhCheck(cv)
  let((counts)
    when(cv~>cellViewType == "schematic"
      counts = schCheck(cv)
      unless(counts && car(counts) == 0
        vhFail("E_CDF_VERIFY" sprintf(nil "schCheck failed for %s: %L" cv~>cellName counts))))
  )
)

procedure(vhVerify(cv expected)
  foreach(mapcar row expected
    let((i p prop)
      i = dbFindAnyInstByName(cv car(row))
      p = when(i get(cdfGetInstCDF(i) cadr(row)))
      prop = when(i dbFindProp(i cadr(row)))
      unless(p && vhValuesMatch(p~>value cadddr(row))
        vhFail("E_CDF_VERIFY" sprintf(nil "CDF readback mismatch for %s/%s (expected %L, got %L)"
          car(row) cadr(row) cadddr(row) when(p p~>value))))
      list(car(row) cadr(row) caddr(row) cadddr(row) p~>value prop~>value nth(4 row))
    )
  )
)

procedure(vhWritable(lib cell view)
  let((cv)
    unless(ddGetObj(lib cell view) vhFail("E_SANDBOX" "Missing target view"))
    cv = dbOpenCellViewByType(lib cell view "" "a")
    unless(cv && member(cv~>mode '("a" "w"))
      when(cv dbClose(cv))
      vhFail("E_LOCK" sprintf(nil "Cannot lock %s/%s/%s" lib cell view)))
    cv
  )
)

procedure(vhRelease(cv)
  when(cv && dbValidP(cv)
    if(dbIsCellViewModified(cv) then dbPurge(cv) else dbClose(cv)))
)

procedure(vhEditView(lib cell view changes)
  let((cv expected pending actual errors res savedIssue msg)
    vhAssertClosed(lib cell view)
    cv = vhWritable(lib cell view)
    unwindProtect(
      progn(
        foreach(ch changes
          savedIssue = vhIssue
          vhIssue = nil
          res = errset(vhChange(cv car(ch) cadr(ch) caddr(ch)) nil)
          if(res then
            expected = cons(car(res) expected)
            vhIssue = savedIssue
          else
            msg = if(vhIssue then cadr(vhIssue) else sprintf(nil "%L" errset.errset))
            vhIssue = savedIssue
            errors = cons(msg errors)))
        when(errors
          vhFail("E_CDF_VERIFY"
            sprintf(nil "%d parameter error(s) in %s/%s: %s"
              length(errors) cell view buildString(reverse(errors) "; "))))
        expected = reverse(expected)
        vhCheck(cv)
        pending = vhVerify(cv expected)
        vhWritten = t
        unless(dbSave(cv) vhFail("E_CDF_VERIFY" "dbSave failed"))
        unless(dbClose(cv) vhFail("E_CDF_VERIFY" "Cannot close saved cellview"))
        cv = vhOpenRead(lib cell view)
        actual = vhVerify(cv expected)
        unless(equal(actual pending) vhFail("E_CDF_VERIFY" "Saved OA properties changed"))
        actual
      )
      vhRelease(cv)
    )
  )
)

vhPreviewWin = nil
vhSavedBBox = nil

procedure(vhGuiActive()
  car(errset(hiGraphicMode() nil))
)

procedure(vhGraphicWindows()
  setof(w hiGetWindowList()
    or(
      car(errset(hiGetWidgetType(w) nil)) == "graphics"
      car(errset(geGetEditCellView(w) nil))))
)

procedure(vhValidWin(w)
  w && windowp(w) && member(w hiGetWindowList())
)

procedure(vhViewType(lib cell view)
  let((cv vt)
    cv = car(errset(dbOpenCellViewByType(lib cell view "" "r") nil))
    when(cv
      vt = cv~>cellViewType
      errset(dbClose(cv) nil))
    cond(
      (stringp(vt) && vt != "" vt)
      (view == "schematic" "schematic")
      (view == "layout" "maskLayout")
      (view == "symbol" "schematicSymbol")
      (t ""))
  )
)

procedure(vhFindWin(lib cell view)
  car(setof(w vhGraphicWindows()
    let((c) c = car(errset(geGetEditCellView(w) nil))
      c && c~>libName == lib && c~>cellName == cell && c~>viewName == view)))
)

procedure(vhFitWindow(win)
  let((box w h cv)
    when(vhValidWin(win)
      errset(hiRaiseWindow(win) nil)
      when(getShellEnvVar("VH_WM_ACTIVE") != "1"
        box = car(errset(hiGetMaxScreenCoords() nil))
        when(box && listp(box) && length(box) == 2
          w = car(box)
          h = cadr(box)
          when(numberp(w) && numberp(h) && w > 300 && h > 200
            errset(hiResizeWindow(win list(0:0 w:h)) nil))))
      cv = car(errset(geGetEditCellView(win) nil))
      when(cv && cv~>cellViewType == "maskLayout"
        if(isCallable('leSetStopLevelToMaxHierDepth)
          then errset(leSetStopLevelToMaxHierDepth(win) nil)
          else errset(win~>stopLevel = 31 nil)))
      errset(hiZoomAbsoluteScale(win 0.92) nil)
      errset(hiRedraw(win) nil)
      t)
  )
)

procedure(vhCloseLibViews(lib)
  let((cv)
    when(vhGuiActive()
      foreach(w vhGraphicWindows()
        cv = car(errset(geGetEditCellView(w) nil))
        when(cv && cv~>libName == lib
          when(w == vhPreviewWin vhPreviewWin = nil)
          errset(hiCloseWindow(w) nil))))
    foreach(open dbGetOpenCellViews()
      when(open~>libName == lib
        errset(if(dbIsCellViewModified(open) then dbPurge(open) else dbClose(open)) nil)))
    t
  )
)

procedure(vhScratchDirty(lib)
  let((dirty)
    foreach(open dbGetOpenCellViews()
      when(open~>libName == lib && dbIsCellViewModified(open)
        dirty = cons(list(open~>cellName open~>viewName) dirty)))
    dirty
  )
)

procedure(vhCloseReadOnly(lib cell view)
  let((cv allowNonHuman)
    allowNonHuman = !boundp('vhControlMode) || vhControlMode != "human"
    when(vhGuiActive()
      foreach(w vhGraphicWindows()
        cv = car(errset(geGetEditCellView(w) nil))
        when(cv && cv~>libName == lib && cv~>cellName == cell && cv~>viewName == view
            && !dbIsCellViewModified(cv)
            && (cv~>mode == "r" || allowNonHuman)
          vhSavedBBox = car(errset(hiGetAbsWindowScreenBBox(w) nil))
          when(w == vhPreviewWin vhPreviewWin = nil)
          errset(hiCloseWindow(w) nil))))
    foreach(open dbGetOpenCellViews()
      when(open~>libName == lib && open~>cellName == cell && open~>viewName == view
          && !dbIsCellViewModified(open)
          && (open~>mode == "r" || allowNonHuman)
        errset(dbClose(open) nil)))
    t
  )
)

procedure(vhToFloat(v)
  cond(
    (floatp(v) v)
    (fixp(v) float(v))
    (stringp(v) atof(v))
    (t 0.0)
  )
)

procedure(vhFocusView(lib cell view instName @optional bbox)
  let((win cv inst existing vt opened x1 y1 x2 y2 pad)
    if(!vhGuiActive() then nil
    else
      unless(ddGetObj(lib cell view)
        vhFail("E_SANDBOX" sprintf(nil "Missing view %s/%s/%s" lib cell view)))
      existing = vhFindWin(lib cell view)
      vt = vhViewType(lib cell view)
      cond(
        (existing win = existing)
        (vhValidWin(vhPreviewWin)
          opened = car(errset(
            geOpen(?window vhPreviewWin ?lib lib ?cell cell ?view view ?viewType vt ?mode "r") nil))
          win = cond(
            (vhValidWin(opened) opened)
            (vhFindWin(lib cell view))
            (vhValidWin(vhPreviewWin) vhPreviewWin)
            (t nil)))
        (t
          opened = car(errset(
            geOpen(?lib lib ?cell cell ?view view ?viewType vt ?mode "r") nil))
          win = cond(
            (vhValidWin(opened) opened)
            (vhFindWin(lib cell view))
            (t nil))))
      when(vhValidWin(win)
        vhPreviewWin = win
        if(listp(bbox) && length(bbox) == 4 then
          x1 = vhToFloat(nth(0 bbox))
          y1 = vhToFloat(nth(1 bbox))
          x2 = vhToFloat(nth(2 bbox))
          y2 = vhToFloat(nth(3 bbox))
          pad = max(1.5 0.75 * max(abs(x2 - x1) abs(y2 - y1)))
          errset(hiRaiseWindow(win) nil)
          errset(hiZoomIn(win list(list(min(x1 x2) - pad min(y1 y2) - pad)
                                   list(max(x1 x2) + pad max(y1 y2) + pad))) nil)
        else
          vhFitWindow(win))
        when(instName && instName != ""
          cv = car(errset(geGetEditCellView(win) nil))
          inst = when(cv dbFindAnyInstByName(cv instName))
          when(inst
            errset(geDeselectAll(win) nil)
            errset(geSelectFig(inst) nil)))
        errset(hiRedraw(win) nil)
        list(lib cell view instName t)))
  )
)

procedure(vhEnterHuman(lib cell view)
  let((win cv existing vt opened)
    vhControlMode = "human"
    when(vhGuiActive() && lib && cell && view && ddGetObj(lib cell view)
      existing = vhFindWin(lib cell view)
      vt = vhViewType(lib cell view)
      cond(
        (existing
          win = existing
          cv = car(errset(geGetEditCellView(win) nil))
          when(cv && cv~>mode == "r"
            errset(geChangeEditMode("a" win) nil)))
        (vhValidWin(vhPreviewWin)
          opened = car(errset(
            geOpen(?window vhPreviewWin ?lib lib ?cell cell ?view view ?viewType vt ?mode "a") nil))
          win = cond(
            (vhValidWin(opened) opened)
            (vhFindWin(lib cell view))
            (vhValidWin(vhPreviewWin) vhPreviewWin)
            (t nil)))
        (t
          opened = car(errset(
            geOpen(?lib lib ?cell cell ?view view ?viewType vt ?mode "a") nil))
          win = cond(
            (vhValidWin(opened) opened)
            (vhFindWin(lib cell view))
            (t nil))))
      when(vhValidWin(win)
        vhPreviewWin = win
        vhFitWindow(win)))
    list("human" if(vhValidWin(vhPreviewWin) then t else nil))
  )
)

procedure(vhLeaveHuman(discardUnsaved @optional saveUnsaved)
  let((form dirty cv)
    errset(
      progn(
        form = hiGetCurrentForm()
        when(form && hiIsFormDisplayed(form) hiFormCancel(form))
      ) nil)
    when(saveUnsaved
      foreach(open dbGetOpenCellViews()
        when(dbIsCellViewModified(open)
          when(open~>cellViewType == "schematic"
            errset(schCheck(open) nil))
          errset(dbSave(open) nil))))
    foreach(open dbGetOpenCellViews()
      when(dbIsCellViewModified(open)
        dirty = cons(list(open~>libName open~>cellName open~>viewName) dirty)))
    if(dirty && !discardUnsaved then
      list("unsaved" dirty)
    else
      when(dirty && discardUnsaved
        when(vhGuiActive()
          foreach(w vhGraphicWindows()
            cv = car(errset(geGetEditCellView(w) nil))
            when(cv && dbIsCellViewModified(cv)
              errset(dbPurge(cv) nil))))
        foreach(open dbGetOpenCellViews()
          when(dbIsCellViewModified(open) errset(dbPurge(open) nil))))
      when(vhGuiActive()
        foreach(w vhGraphicWindows()
          cv = car(errset(geGetEditCellView(w) nil))
          when(cv && member(cv~>mode '("a" "w")) && !dbIsCellViewModified(cv)
            errset(geChangeEditMode("r" w) nil)
            cv = car(errset(geGetEditCellView(w) nil))
            when(cv && member(cv~>mode '("a" "w"))
              errset(hiCloseWindow(w) nil)))))
      vhControlMode = "agent"
      list("ok" nil))
  )
)

procedure(vhGuiAction(action)
  let((win cv saved)
    if(!vhGuiActive() then
      list(action nil "GUI inactive")
    else
      win = cond(
        (vhValidWin(vhPreviewWin) vhPreviewWin)
        (vhValidWin(hiGetCurrentWindow()) hiGetCurrentWindow())
        (t car(vhGraphicWindows())))
      cond(
        (action == "fit"
          if(vhValidWin(win) then
            vhFitWindow(win)
            list("fit" t nil)
          else
            list("fit" nil "No open graphic window")))
        (action == "lib_manager"
          if(isCallable('ddsOpenLibManager) then
            errset(ddsOpenLibManager() nil)
            list("lib_manager" t nil)
          else
            list("lib_manager" nil "Library Manager unavailable")))
        (action == "undo"
          if(vhControlMode != "human" then
            vhFail("E_LOCK" "Undo requires human control mode")
          else
            when(vhValidWin(win) errset(hiSetCurrentWindow(win) nil))
            errset(hiUndo() nil)
            when(vhValidWin(win) errset(hiRedraw(win) nil))
            list("undo" t nil)))
        (action == "check_save"
          if(vhControlMode != "human" then
            vhFail("E_LOCK" "Check & Save requires human control mode")
          else
            saved = 0
            foreach(open dbGetOpenCellViews()
              when(member(open~>mode '("a" "w"))
                when(open~>cellViewType == "schematic"
                  errset(schCheck(open) nil))
                when(car(errset(dbSave(open) nil))
                  saved = saved + 1)))
            when(vhValidWin(win) errset(hiRedraw(win) nil))
            list("check_save" t saved)))
        (t vhFail("E_CONN" sprintf(nil "Unknown GUI action: %s" action))))
    )
  )
)

procedure(vhAssertClosed(lib cell view)
  let((held)
    vhCloseReadOnly(lib cell view)
    held = car(setof(cv dbGetOpenCellViews()
      cv~>libName == lib && cv~>cellName == cell && cv~>viewName == view))
    when(held
      vhFail("E_LOCK" sprintf(nil "Close %s/%s/%s first (mode=%L modified=%L)"
        lib cell view held~>mode dbIsCellViewModified(held))))
  )
)

procedure(vhCounter(lib cell view)
  let((open cv)
    if(!ddGetObj(lib cell view) then
      nil
    else
      open = car(setof(c dbGetOpenCellViews()
        c~>libName == lib && c~>cellName == cell && c~>viewName == view))
      if(open && !dbIsCellViewModified(open) then
        dbGetCellViewCounter(open)
      else
        vhAssertClosed(lib cell view)
        cv = vhOpenRead(lib cell view)
        unwindProtect(dbGetCellViewCounter(cv) dbClose(cv))))
  )
)

procedure(vhCounters(lib pairs)
  foreach(mapcar pair pairs vhCounter(lib car(pair) cadr(pair)))
)

procedure(vhInstall(scratch target cell view)
  let((cv)
    cv = vhOpenRead(scratch cell view)
    unwindProtect(vhCopy(cv target cell view t t) dbClose(cv))
    unless(equal(vhReadParams(scratch cell view) vhReadParams(target cell view))
      vhFail("E_CDF_VERIFY" sprintf(nil "Committed OA parameters differ: %s/%s" cell view)))
    t
  )
)

; Back up every target in Scratch before the first save. Keep the undo copy
; if OA itself refuses a restore. Neither backup nor cleanup writes to source.
procedure(vhBatch(scratch path target groups)
  let((commit cell view cv undo backups results done vhWritten failure)
    unless(ddGetObj(scratch)~>readPath == path
      vhFail("E_SANDBOX" "Scratch library binding changed"))
    commit = target != scratch
    when(commit && techGetTechLibName(ddGetObj(target)) != techGetTechLibName(ddGetObj(scratch))
      vhFail("E_SANDBOX" "Source and Scratch technology bindings differ"))
    unwindProtect(
      progn(
        foreach(group groups
          cell = car(group)
          view = cadr(group)
          vhAssertClosed(scratch cell view)
          when(commit
            vhAssertClosed(target cell view)
            unless(isWritable(cadddr(group))
              vhFail("E_SANDBOX" sprintf(nil "Read-only target: %s/%s" cell view)))
            ; schCheck itself modifies the view. Publish only the saved copy.
            cv = vhWritable(scratch cell view)
            unwindProtect(vhCheck(cv) vhRelease(cv)))
          cv = vhOpenRead(target cell view)
          unwindProtect(
            progn(
              when(commit && (cv~>fileName != cadddr(group)
                  || (caddr(group) && dbGetCellViewCounter(cv) != atoi(caddr(group))))
                vhFail("E_SANDBOX" sprintf(nil "Source changed: %s/%s" cell view)))
              undo = symbolToString(gensym("vhUndo"))
              while(ddGetObj(scratch undo) undo = symbolToString(gensym("vhUndo")))
              vhCopy(cv scratch undo view nil)
              backups = cons(list(undo group) backups)
            )
            dbClose(cv))
        )
        foreach(entry reverse(backups)
          let((group answer)
            group = cadr(entry)
            cell = car(group)
            view = cadr(group)
            vhWritten = nil
            unwindProtect(
              answer = if(commit then vhInstall(scratch target cell view)
                else vhEditView(scratch cell view caddr(group)))
              when(vhWritten nconc(entry list(t))))
            results = cons(list(cell view answer) results)
          )
        )
        done = t
        reverse(results)
      )
      progn(
        foreach(entry backups
          undo = car(entry)
          cell = caadr(entry)
          view = cadadr(entry)
          if(!done && caddr(entry) && !errset(
              progn(
                cv = vhOpenRead(scratch undo view)
                unwindProtect(vhCopy(cv target cell view t) dbClose(cv))) t)
            then failure = undo
            else errset(ddDeleteObj(ddGetObj(scratch undo)) t))
        )
        when(failure vhFail("E_SANDBOX" strcat("Restore failed. Retained Scratch backup " failure)))
      )
    )
  )
)

procedure(vhLayoutSummary(lib cell view)
  let((cv layerCounts viaCounts mosaics prBox layers vias)
    cv = vhOpenRead(lib cell view)
    unwindProtect(
      progn(
        layerCounts = makeTable("vhLayers" 0)
        viaCounts = makeTable("vhVias" 0)
        foreach(sh cv~>shapes
          let((key)
            key = list(sh~>layerName sh~>purpose)
            layerCounts[key] = layerCounts[key] + 1))
        foreach(v cv~>vias
          let((vname)
            vname = or(v~>viaHeader~>viaDefName "via")
            viaCounts[vname] = viaCounts[vname] + 1))
        mosaics = foreach(mapcar m cv~>mosaics
          list(m~>name m~>libName m~>cellName m~>viewName m~>rows m~>columns m~>bBox))
        prBox = when(cv~>prBoundary cv~>prBoundary~>bBox)
        foreach(k layerCounts
          layers = cons(list(car(k) cadr(k) layerCounts[k]) layers))
        foreach(k viaCounts
          vias = cons(list(k viaCounts[k]) vias))
        list(cv~>cellViewType layers vias mosaics prBox cv~>bBox)
      )
      dbClose(cv))
  )
)

procedure(vhReadParamsExt(lib cell view)
  let((cv rows)
    cv = vhOpenRead(lib cell view)
    unwindProtect(
      progn(
        foreach(i cv~>instances
          let((cdf)
            cdf = car(errset(cdfGetInstCDF(i) nil))
            when(cdf
              foreach(p cdf~>parameters
                rows = cons(list(i~>name "cdf" p~>name p~>value p~>defValue) rows))))
          foreach(p i~>prop
            rows = cons(list(i~>name "prop" p~>name p~>value nil) rows)))
        rows)
      dbClose(cv))
  )
)

procedure(vhTopology(lib cell view)
  let((cv insts terms nets layers layerCounts)
    cv = vhOpenRead(lib cell view)
    unwindProtect(
      progn(
        insts = foreach(mapcar i cv~>instances
          list(i~>name i~>libName i~>cellName i~>viewName
            foreach(mapcar it i~>instTerms list(it~>name it~>net~>name))))
        terms = foreach(mapcar term cv~>terminals
          list(term~>name term~>direction term~>net~>name length(term~>pins)))
        nets = foreach(mapcar n cv~>nets
          list(n~>name n~>sigType))
        when(cv~>cellViewType == "maskLayout"
          layerCounts = makeTable("vhDiffLayers" 0)
          foreach(sh cv~>shapes
            let((k) k = list(sh~>layerName sh~>purpose)
              layerCounts[k] = layerCounts[k] + 1))
          foreach(k layerCounts
            layers = cons(list(car(k) cadr(k) layerCounts[k]) layers)))
        list(cv~>cellViewType insts terms nets layers cv~>bBox)
      )
      dbClose(cv))
  )
)

procedure(vhCreateLib(name dir techLib seedCell)
  let((lib cv)
    unless(ddGetObj(name)
      lib = ddCreateLib(name dir)
      unless(lib vhFail("E_SANDBOX" sprintf(nil "Cannot create library %s at %s" name dir)))
      when(techLib && techLib != ""
        unless(techBindTechFile(lib techLib)
          vhFail("E_SANDBOX" sprintf(nil "Cannot bind technology %s to %s" techLib name)))))
    when(seedCell && seedCell != "" && !ddGetObj(name seedCell "schematic")
      cv = dbOpenCellViewByType(name seedCell "schematic" "schematic" "w")
      unless(cv vhFail("E_SANDBOX" sprintf(nil "Cannot seed %s/%s/schematic" name seedCell)))
      unwindProtect(
        progn(
          errset(schCheck(cv) nil)
          unless(dbSave(cv) vhFail("E_SANDBOX" "Cannot save seeded schematic")))
        dbClose(cv)))
    list(name ddGetObj(name)~>readPath car(errset(techGetTechLibName(ddGetObj(name)) nil)))
  )
)

procedure(vhCreateCell(lib cell view viewType)
  let((cv vt)
    vhAssertClosed(lib cell view)
    vt = cond(
      (stringp(viewType) && viewType != "" viewType)
      (view == "layout" "maskLayout")
      (view == "symbol" "schematicSymbol")
      (t "schematic"))
    cv = dbOpenCellViewByType(lib cell view vt "w")
    unless(cv vhFail("E_SANDBOX" sprintf(nil "Cannot create %s/%s/%s (%s)" lib cell view vt)))
    unwindProtect(
      progn(
        when(vt == "schematic" errset(schCheck(cv) nil))
        unless(dbSave(cv) vhFail("E_SANDBOX" sprintf(nil "Cannot save %s/%s/%s" lib cell view)))
        list(cell view cv~>fileName dbGetCellViewCounter(cv)))
      dbClose(cv))
  )
)

procedure(vhDeleteView(lib cell view)
  let((obj)
    vhAssertClosed(lib cell view)
    obj = ddGetObj(lib cell view)
    unless(obj vhFail("E_SANDBOX" sprintf(nil "View not found: %s/%s/%s" lib cell view)))
    unless(ddDeleteObj(obj)
      vhFail("E_SANDBOX" sprintf(nil "Cannot delete view %s/%s/%s" lib cell view)))
    list(lib cell view t)
  )
)

procedure(vhReplaceView(lib cell view viewType)
  let((obj)
    vhAssertClosed(lib cell view)
    obj = ddGetObj(lib cell view)
    when(obj
      unless(ddDeleteObj(obj)
        vhFail("E_SANDBOX" sprintf(nil "Cannot replace existing view %s/%s/%s" lib cell view))))
    vhCreateCell(lib cell view viewType)
  )
)

procedure(vhApplyOps(lib cell view script)
  let((cv res)
    vhAssertClosed(lib cell view)
    cv = vhWritable(lib cell view)
    unwindProtect(
      progn(
        res = errsetstring(script t)
        unless(res vhFail("E_SKILL" sprintf(nil "Patch ops failed: %L" errset.errset)))
        vhCheck(cv)
        unless(dbSave(cv) vhFail("E_CDF_VERIFY" "dbSave failed after patch ops"))
        list(lib cell view dbGetCellViewCounter(cv) car(res))
      )
      vhRelease(cv))
  )
)

; ---- P0.2 Local OA editing primitives ----
procedure(vhMoveInst(cv name xy orient)
  let((inst)
    inst = dbFindAnyInstByName(cv name)
    unless(inst vhFail("E_SANDBOX" sprintf(nil "Instance not found: %s" name)))
    when(xy inst~>xy = xy)
    when(orient && orient != "" inst~>orient = orient)
    list(inst~>name inst~>xy inst~>orient)
  )
)

procedure(vhMoveInstDelta(cv name dx dy orient)
  let((inst cur)
    inst = dbFindAnyInstByName(cv name)
    unless(inst vhFail("E_SANDBOX" sprintf(nil "Instance not found: %s" name)))
    cur = inst~>xy
    inst~>xy = list(car(cur) + float(dx) cadr(cur) + float(dy))
    when(orient && orient != "" inst~>orient = orient)
    list(inst~>name inst~>xy inst~>orient)
  )
)

procedure(vhCopyInst(cv srcName dstName xy orient)
  let((inst copied cur dx dy rot)
    inst = dbFindAnyInstByName(cv srcName)
    unless(inst vhFail("E_SANDBOX" sprintf(nil "Source instance not found: %s" srcName)))
    when(dbFindAnyInstByName(cv dstName)
      vhFail("E_SANDBOX" sprintf(nil "Destination instance already exists: %s" dstName)))
    cur = inst~>xy
    dx = if(xy then float(car(xy)) - float(car(cur)) else 0.0)
    dy = if(xy then float(cadr(xy)) - float(cadr(cur)) else 0.0)
    rot = "R0"
    copied = dbCopyFig(inst cv list(list(dx dy) rot 1.0))
    unless(copied vhFail("E_SKILL" sprintf(nil "dbCopyFig failed for %s" srcName)))
    copied~>name = dstName
    when(xy copied~>xy = xy)
    when(orient && orient != "" copied~>orient = orient)
    list(copied~>name copied~>xy copied~>orient)
  )
)

procedure(vhDeleteInsts(cv names)
  let((deleted missing inst)
    foreach(n names
      inst = dbFindAnyInstByName(cv n)
      if(inst then
        dbDeleteObject(inst)
        deleted = cons(n deleted)
      else
        missing = cons(n missing)))
    when(missing && !deleted
      vhFail("E_SANDBOX" sprintf(nil "Instances not found: %L" reverse(missing))))
    list(reverse(deleted) reverse(missing))
  )
)

procedure(vhMoveGroup(cv names dx dy)
  let((moved inst cur)
    foreach(n names
      inst = dbFindAnyInstByName(cv n)
      unless(inst vhFail("E_SANDBOX" sprintf(nil "Group instance not found: %s" n)))
      cur = inst~>xy
      inst~>xy = list(float(car(cur)) + float(dx) float(cadr(cur)) + float(dy))
      moved = cons(list(inst~>name inst~>xy) moved))
    reverse(moved)
  )
)

procedure(vhCopyGroup(cv names dx dy prefix)
  let((created inst copied dstName)
    foreach(n names
      inst = dbFindAnyInstByName(cv n)
      unless(inst vhFail("E_SANDBOX" sprintf(nil "Group instance not found: %s" n)))
      dstName = strcat(prefix n)
      when(dbFindAnyInstByName(cv dstName)
        vhFail("E_SANDBOX" sprintf(nil "Destination instance already exists: %s" dstName)))
      copied = dbCopyFig(inst cv list(list(float(dx) float(dy)) "R0" 1.0))
      unless(copied vhFail("E_SKILL" sprintf(nil "dbCopyFig failed for %s" n)))
      copied~>name = dstName
      created = cons(list(copied~>name copied~>xy) created))
    reverse(created)
  )
)

procedure(vhBoxOverlaps(b1 b2)
  let((ax0 ay0 ax1 ay1 bx0 by0 bx1 by1)
    if(!b1 || !b2 then t
    else
      ax0 = float(caar(b1))  ay0 = float(cadar(b1))
      ax1 = float(caadr(b1)) ay1 = float(cadadr(b1))
      bx0 = float(car(b2))   by0 = float(cadr(b2))
      bx1 = float(caddr(b2)) by1 = float(cadddr(b2))
      !(ax1 < bx0 || ax0 > bx1 || ay1 < by0 || ay0 > by1))
  )
)

procedure(vhDeleteShapes(cv layer purpose bbox includeVias)
  let((count victims)
    count = 0
    foreach(sh cv~>shapes
      when((!layer || layer == "" || sh~>layerName == layer)
          && (!purpose || purpose == "" || sh~>purpose == purpose)
          && (!bbox || vhBoxOverlaps(sh~>bBox bbox))
        victims = cons(sh victims)))
    foreach(sh victims
      when(dbValidP(sh)
        dbDeleteObject(sh)
        count = count + 1))
    when(includeVias
      victims = nil
      foreach(v cv~>vias
        when(!bbox || vhBoxOverlaps(v~>bBox bbox)
          victims = cons(v victims)))
      foreach(v victims
        when(dbValidP(v)
          dbDeleteObject(v)
          count = count + 1)))
    count
  )
)

procedure(vhSetDisplay(lib cell view showParams showTermLabels)
  let((win)
    win = vhFindWin(lib cell view)
    when(vhValidWin(win)
      when(showParams != "keep"
        errset(win~>instLabelDisplay = if(showParams then "all" else "none") nil))
      when(showTermLabels != "keep"
        errset(win~>termLabelDisplay = if(showTermLabels then t else nil) nil))
      errset(hiRedraw(win) nil))
    list(lib cell view showParams showTermLabels vhValidWin(win))
  )
)

; ---- P0.3 Native OA Schematic -> Spectre Netlist data extraction ----
procedure(vhExtractSimInfo(inst)
  let((cdf baseCdf si pm pairs cur)
    cdf = car(errset(cdfGetInstCDF(inst) nil))
    si = when(cdf cdf~>simInfo->spectre)
    unless(si
      baseCdf = car(errset(cdfGetBaseCellCDF(ddGetObj(inst~>libName inst~>cellName)) nil))
      si = when(baseCdf baseCdf~>simInfo->spectre))
    when(si
      pm = si->propMapping
      when(listp(pm) && car(pm) == nil
        cur = cdr(pm)
        while(cur && cdr(cur)
          pairs = cons(list(sprintf(nil "%s" car(cur)) sprintf(nil "%s" cadr(cur))) pairs)
          cur = cddr(cur)))
      list(
        when(si->componentName sprintf(nil "%s" si->componentName))
        foreach(mapcar tname si->termOrder sprintf(nil "%s" tname))
        foreach(mapcar pname si->instParameters sprintf(nil "%s" pname))
        reverse(pairs)
        foreach(mapcar opname si->otherParameters sprintf(nil "%s" opname))
      ))
  )
)

procedure(vhIsLeafMaster(lib cell)
  let((hasSch)
    cond(
      (member(lib '("analogLib" "basic" "functional" "rfLib" "ahdlLib" "sample")) t)
      (t
        hasSch = ddGetObj(lib cell "schematic")
        !hasSch))
  )
)

procedure(vhCollectNetlistCell(lib cell view visited cells)
  let((key cv terms nets instRows subQueue)
    key = sprintf(nil "%s/%s/%s" lib cell view)
    unless(visited[key]
      visited[key] = t
      cv = vhOpenRead(lib cell view)
      unwindProtect(
        progn(
          terms = foreach(mapcar term cv~>terminals
            list(term~>name term~>direction term~>net~>name))
          nets = foreach(mapcar n cv~>nets
            list(n~>name n~>sigType n~>isGlobal))
          foreach(i cv~>instances
            let((ilib icell iview isSub itPairs si cdf cdfRows propRows)
              ilib = i~>libName
              icell = i~>cellName
              iview = i~>viewName
              isSub = !vhIsLeafMaster(ilib icell)
              when(isSub
                subQueue = cons(list(ilib icell "schematic") subQueue))
              itPairs = foreach(mapcar it i~>instTerms
                list(it~>name it~>net~>name))
              si = unless(isSub vhExtractSimInfo(i))
              cdf = car(errset(cdfGetInstCDF(i) nil))
              when(cdf
                foreach(p cdf~>parameters
                  when(p~>value != nil && p~>value != ""
                    cdfRows = cons(list(p~>name p~>value p~>defValue) cdfRows))))
              foreach(p i~>prop
                when(p~>value != nil && p~>value != ""
                  propRows = cons(list(p~>name p~>value) propRows)))
              instRows = cons(
                list(i~>name ilib icell iview isSub itPairs si reverse(cdfRows) reverse(propRows))
                instRows)))
          cells[key] = list(lib cell view terms nets reverse(instRows))
        )
        dbClose(cv))
      foreach(sub reverse(subQueue)
        vhCollectNetlistCell(car(sub) cadr(sub) caddr(sub) visited cells))
    )
  )
)

procedure(vhExportNetlistData(lib cell view)
  let((visited cells out)
    visited = makeTable("vhNlVis" nil)
    cells = makeTable("vhNlCells" nil)
    vhCollectNetlistCell(lib cell view visited cells)
    foreach(k cells
      out = cons(cells[k] out))
    list(lib cell view out)
  )
)

; ---- P1.1 Automatic Symbol Generation & Schematic Geometry Reader ----
procedure(vhClassifyPinSide(name direction)
  let((low)
    low = lowerCase(name)
    cond(
      (rexMatchp("^(vdd|avdd|dvdd|vcc|vp|vpos|vsup)" low) "top")
      (rexMatchp("^(vss|avss|dvss|gnd|vn|vneg|sub)" low) "bottom")
      (direction == "input" "left")
      (direction == "output" "right")
      (rexMatchp("^(out|vout|vo|y[0-9]*|q[0-9]*|qb)" low) "right")
      (rexMatchp("^(in|vin|vi|vb|ib|clk|en|rst|sel|a[0-9]*|b[0-9]*)" low) "left")
      (t "left"))
  )
)

procedure(vhCreateSymbol(lib cell @optional sourceView)
  let((srcView schCv symCv terms leftPins rightPins topPins botPins
       nLeft nRight nTop nBot bodyW bodyH halfW halfH
       step pinStub x0 x1 y0 y1 net term pinFig pinRec
       createdPins)
    srcView = if(stringp(sourceView) && sourceView != "" then sourceView else "schematic")
    vhAssertClosed(lib cell "symbol")
    schCv = vhOpenRead(lib cell srcView)
    unwindProtect(
      terms = foreach(mapcar term schCv~>terminals
        list(term~>name term~>direction))
      dbClose(schCv))
    foreach(item terms
      let((side)
        side = vhClassifyPinSide(car(item) cadr(item))
        cond(
          (side == "top" topPins = cons(item topPins))
          (side == "bottom" botPins = cons(item botPins))
          (side == "right" rightPins = cons(item rightPins))
          (t leftPins = cons(item leftPins)))))
    leftPins = reverse(leftPins)
    rightPins = reverse(rightPins)
    topPins = reverse(topPins)
    botPins = reverse(botPins)
    step = 0.25
    pinStub = 0.25
    nLeft = max(1 length(leftPins))
    nRight = max(1 length(rightPins))
    nTop = max(1 length(topPins))
    nBot = max(1 length(botPins))
    bodyH = max(1.0 (max(nLeft nRight) + 1) * step)
    bodyW = max(1.5 (max(nTop nBot) + 1) * step + 0.75)
    halfW = bodyW / 2.0
    halfH = bodyH / 2.0
    x0 = -halfW  x1 = halfW
    y0 = -halfH  y1 = halfH

    symCv = dbOpenCellViewByType(lib cell "symbol" "schematicSymbol" "w")
    unless(symCv vhFail("E_SANDBOX" sprintf(nil "Cannot open %s/%s/symbol for writing" lib cell)))
    unwindProtect(
      progn(
        ; Selection box + body rectangle
        dbCreateRect(symCv list("instance" "drawing")
          list(list(x0 - pinStub y0 - pinStub) list(x1 + pinStub y1 + pinStub)))
        dbCreateRect(symCv list("device" "drawing")
          list(list(x0 y0) list(x1 y1)))

        ; Helper loop for left pins
        let((idx py)
          idx = 0
          foreach(item leftPins
            py = y1 - (idx + 1) * (bodyH / float(length(leftPins) + 1))
            py = round(py / 0.0625) * 0.0625
            dbCreateLine(symCv list("device" "drawing") list(list(x0 - pinStub py) list(x0 py)))
            pinFig = dbCreateRect(symCv list("pin" "drawing")
              list(list(x0 - pinStub - 0.025 py - 0.025) list(x0 - pinStub + 0.025 py + 0.025)))
            net = dbMakeNet(symCv car(item))
            term = dbCreateTerm(net car(item) cadr(item))
            dbCreatePin(net pinFig car(item))
            dbCreateLabel(symCv list("pin" "label") list(x0 + 0.0625 py)
              car(item) "centerLeft" "R0" "stick" 0.0625)
            createdPins = cons(list(car(item) cadr(item) "left" list(x0 - pinStub py)) createdPins)
            idx = idx + 1))

        ; Right pins
        let((idx py)
          idx = 0
          foreach(item rightPins
            py = y1 - (idx + 1) * (bodyH / float(length(rightPins) + 1))
            py = round(py / 0.0625) * 0.0625
            dbCreateLine(symCv list("device" "drawing") list(list(x1 py) list(x1 + pinStub py)))
            pinFig = dbCreateRect(symCv list("pin" "drawing")
              list(list(x1 + pinStub - 0.025 py - 0.025) list(x1 + pinStub + 0.025 py + 0.025)))
            net = dbMakeNet(symCv car(item))
            term = dbCreateTerm(net car(item) cadr(item))
            dbCreatePin(net pinFig car(item))
            dbCreateLabel(symCv list("pin" "label") list(x1 - 0.0625 py)
              car(item) "centerRight" "R0" "stick" 0.0625)
            createdPins = cons(list(car(item) cadr(item) "right" list(x1 + pinStub py)) createdPins)
            idx = idx + 1))

        ; Top pins (power)
        let((idx px)
          idx = 0
          foreach(item topPins
            px = x0 + (idx + 1) * (bodyW / float(length(topPins) + 1))
            px = round(px / 0.0625) * 0.0625
            dbCreateLine(symCv list("device" "drawing") list(list(px y1) list(px y1 + pinStub)))
            pinFig = dbCreateRect(symCv list("pin" "drawing")
              list(list(px - 0.025 y1 + pinStub - 0.025) list(px + 0.025 y1 + pinStub + 0.025)))
            net = dbMakeNet(symCv car(item))
            term = dbCreateTerm(net car(item) cadr(item))
            dbCreatePin(net pinFig car(item))
            dbCreateLabel(symCv list("pin" "label") list(px y1 - 0.0625)
              car(item) "upperCenter" "R0" "stick" 0.0625)
            createdPins = cons(list(car(item) cadr(item) "top" list(px y1 + pinStub)) createdPins)
            idx = idx + 1))

        ; Bottom pins (ground)
        let((idx px)
          idx = 0
          foreach(item botPins
            px = x0 + (idx + 1) * (bodyW / float(length(botPins) + 1))
            px = round(px / 0.0625) * 0.0625
            dbCreateLine(symCv list("device" "drawing") list(list(px y0 - pinStub) list(px y0)))
            pinFig = dbCreateRect(symCv list("pin" "drawing")
              list(list(px - 0.025 y0 - pinStub - 0.025) list(px + 0.025 y0 - pinStub + 0.025)))
            net = dbMakeNet(symCv car(item))
            term = dbCreateTerm(net car(item) cadr(item))
            dbCreatePin(net pinFig car(item))
            dbCreateLabel(symCv list("pin" "label") list(px y0 + 0.0625)
              car(item) "lowerCenter" "R0" "stick" 0.0625)
            createdPins = cons(list(car(item) cadr(item) "bottom" list(px y0 - pinStub)) createdPins)
            idx = idx + 1))

        ; Standard Cadence symbol annotation labels
        dbCreateLabel(symCv list("annotate" "drawing7") list(0.0 y1 + 0.0625)
          "[@instanceName]" "lowerCenter" "R0" "stick" 0.0625)
        dbCreateLabel(symCv list("annotate" "drawing") list(0.0 0.0)
          "[@cellName]" "centerCenter" "R0" "stick" 0.075)
        unless(dbSave(symCv)
          vhFail("E_SANDBOX" sprintf(nil "Cannot save %s/%s/symbol" lib cell)))
        list(cell "symbol" symCv~>fileName dbGetCellViewCounter(symCv) reverse(createdPins))
      )
      dbClose(symCv))
  )
)

procedure(vhBBoxCenter(bb)
  when(bb && listp(bb) && length(bb) == 2
    list((float(caar(bb)) + float(caadr(bb))) / 2.0
         (float(cadar(bb)) + float(cadadr(bb))) / 2.0))
)

procedure(vhSchematicGeo(lib cell view)
  let((cv instRows wireRows labelRows pinRows)
    cv = vhOpenRead(lib cell view)
    unwindProtect(
      progn(
        foreach(i cv~>instances
          let((tRows pRows cdf)
            foreach(it i~>instTerms
              let((tCenter masterTerm pinFig tBox)
                masterTerm = it~>term
                pinFig = when(masterTerm && masterTerm~>pins car(masterTerm~>pins)~>fig)
                when(pinFig
                  tBox = dbTransformBBox(pinFig~>bBox i~>transform)
                  tCenter = vhBBoxCenter(tBox))
                tRows = cons(list(it~>name it~>net~>name tCenter) tRows)))
            cdf = car(errset(cdfGetInstCDF(i) nil))
            when(cdf
              foreach(p cdf~>parameters
                when(p~>value != nil && p~>value != "" && !equal(p~>value p~>defValue)
                    && member(p~>name '("w" "l" "wf" "fingers" "nf" "m" "simM" "r" "c" "vdc" "idc" "ac" "model"))
                  pRows = cons(list(p~>name p~>value) pRows))))
            instRows = cons(
              list(i~>name i~>libName i~>cellName i~>viewName i~>xy i~>orient i~>bBox
                reverse(tRows) reverse(pRows))
              instRows)))
        foreach(sh cv~>shapes
          cond(
            (sh~>layerName == "wire" && sh~>purpose == "drawing" && sh~>points
              wireRows = cons(list(sh~>points when(sh~>net sh~>net~>name)) wireRows))
            ((sh~>objType == "label") && (sh~>layerName == "wire" || sh~>layerName == "pin")
              labelRows = cons(list(sh~>theLabel sh~>xy sh~>orient sh~>height
                when(sh~>net sh~>net~>name)) labelRows))))
        foreach(term cv~>terminals
          let((pFig pBox pCenter)
            pFig = when(term~>pins car(term~>pins)~>fig)
            pBox = when(pFig pFig~>bBox)
            pCenter = vhBBoxCenter(pBox)
            pinRows = cons(list(term~>name term~>direction term~>net~>name pCenter pBox) pinRows)))
        list(cv~>cellViewType cv~>bBox reverse(instRows) reverse(wireRows)
          reverse(labelRows) reverse(pinRows))
      )
      dbClose(cv))
  )
)

; ---- P1.2 Analog Layout Primitives ----
procedure(vhCreateLayoutUnit(cv lib cell view name xy orient paramPairs)
  let((master inst)
    master = dbOpenCellViewByType(lib cell view "" "r")
    unless(master vhFail("E_SANDBOX" sprintf(nil "Cannot open layout master %s/%s/%s" lib cell view)))
    unwindProtect(
      progn(
        inst = dbCreateParamInst(cv master name xy orient 1 nil)
        unless(inst vhFail("E_SKILL" sprintf(nil "dbCreateParamInst failed for %s" name)))
        when(paramPairs
          vhApplyParams(cv name paramPairs))
        inst
      )
      dbClose(master))
  )
)

procedure(vhPlaceMatchedPair(cv lib cell view baseA baseB xy pattern units
    paramsA paramsB spacing dummies orient rows)
  let((seq rowCount totalCols pitchX pitchY x0 y0 placed probeInst probeBox
       idx rowIdx colIdx role uIdxA uIdxB dIdx uname pList px py inst)
    units = max(1 units)
    rows = if(numberp(rows) && rows >= 2 then 2 else 1)
    spacing = if(numberp(spacing) && spacing >= 0 then float(spacing) else 0.25)
    x0 = float(car(xy))
    y0 = float(cadr(xy))
    orient = if(stringp(orient) && orient != "" then orient else "R0")

    ; Build 1D or 2D sequence of roles: "A", "B", "D"
    cond(
      (rows == 2 && pattern == "common_centroid"
        ; 2-row cross-coupled quad: row 0 = [D] A B ... [D], row 1 = [D] B A ... [D]
        let((r0 r1 k)
          for(k 0 units - 1
            if(mod(k 2) == 0 then
              r0 = append(r0 list("A" "B"))
              r1 = append(r1 list("B" "A"))
            else
              r0 = append(r0 list("B" "A"))
              r1 = append(r1 list("A" "B"))))
          when(dummies
            r0 = append(list("D") append(r0 list("D")))
            r1 = append(list("D") append(r1 list("D"))))
          seq = list(r0 r1)))
      (pattern == "common_centroid"
        ; 1D common centroid: A B B A (repeating symmetric pairs)
        let((r0 half k)
          if(units == 1 then
            r0 = list("A" "B")
          else
            half = units / 2
            for(k 0 half - 1
              r0 = append(r0 list("A" "B")))
            when(mod(units 2) == 1
              r0 = append(r0 list("A" "B")))
            for(k 0 half - 1
              r0 = append(r0 list("B" "A"))))
          when(dummies
            r0 = append(list("D") append(r0 list("D"))))
          seq = list(r0)))
      (t
        ; Interdigitated: A B A B ...
        let((r0 k)
          for(k 0 units - 1
            r0 = append(r0 list("A" "B")))
          when(dummies
            r0 = append(list("D") append(r0 list("D"))))
          seq = list(r0))))

    ; Probe actual PCell bbox width/height from first unit so pitch is PDK-accurate
    probeInst = vhCreateLayoutUnit(cv lib cell view "__vh_probe_mp__" list(x0 y0) orient paramsA)
    probeBox = probeInst~>bBox
    pitchX = (float(caadr(probeBox)) - float(caar(probeBox))) + spacing
    pitchY = (float(cadadr(probeBox)) - float(cadar(probeBox))) + max(spacing 0.4)
    dbDeleteObject(probeInst)

    uIdxA = 0  uIdxB = 0  dIdx = 0  rowIdx = 0
    foreach(rowList seq
      colIdx = 0
      foreach(role rowList
        cond(
          (role == "A"
            uname = if(units == 1 && rows == 1 then baseA else sprintf(nil "%s_%d" baseA uIdxA))
            uIdxA = uIdxA + 1
            pList = paramsA)
          (role == "B"
            uname = if(units == 1 && rows == 1 then baseB else sprintf(nil "%s_%d" baseB uIdxB))
            uIdxB = uIdxB + 1
            pList = paramsB)
          (t
            uname = sprintf(nil "%s_%s_DMY_%d" baseA baseB dIdx)
            dIdx = dIdx + 1
            pList = paramsA))
        px = x0 + colIdx * pitchX
        py = y0 + rowIdx * pitchY
        inst = vhCreateLayoutUnit(cv lib cell view uname list(px py) orient pList)
        placed = cons(list(inst~>name role inst~>xy inst~>bBox) placed)
        colIdx = colIdx + 1)
      rowIdx = rowIdx + 1)
    reverse(placed)
  )
)

procedure(vhFindViaDef(cv viaName)
  let((tf vd)
    tf = techGetTechFile(cv)
    when(tf && viaName && viaName != ""
      vd = techFindViaDefByName(tf viaName))
    vd
  )
)

procedure(vhBusMultifinger(cv instNames netS netD netG busLayer strapLayer busWidth viaName pitchOffset)
  let((groups bx0 bx1 by0 by1 viaDef created)
    busWidth = if(numberp(busWidth) && busWidth > 0 then float(busWidth) else 0.2)
    pitchOffset = if(numberp(pitchOffset) && pitchOffset > 0 then float(pitchOffset) else 0.45)
    groups = makeTable("vhTermBoxes" nil)
    viaDef = vhFindViaDef(cv viaName)
    foreach(iname instNames
      let((inst ib)
        inst = dbFindAnyInstByName(cv iname)
        unless(inst vhFail("E_SANDBOX" sprintf(nil "Instance not found for bus_multifinger: %s" iname)))
        ib = inst~>bBox
        when(ib
          bx0 = if(bx0 then min(bx0 float(caar(ib))) else float(caar(ib)))
          by0 = if(by0 then min(by0 float(cadar(ib))) else float(cadar(ib)))
          bx1 = if(bx1 then max(bx1 float(caadr(ib))) else float(caadr(ib)))
          by1 = if(by1 then max(by1 float(cadadr(ib))) else float(cadadr(ib))))
        when(inst~>master
          foreach(term inst~>master~>terminals
            let((tKey)
              tKey = upperCase(term~>name)
              foreach(pin term~>pins
                when(pin~>fig && pin~>fig~>bBox
                  groups[tKey] = cons(dbTransformBBox(pin~>fig~>bBox inst~>transform) groups[tKey]))))))))
    unless(bx0 vhFail("E_SANDBOX" "No instances found for bus_multifinger"))

    ; Strap each requested terminal (G -> bottom bus, S -> top bus 1, D -> top bus 2)
    foreach(spec list(
        list("G" netG by0 - pitchOffset)
        list("S" netS by1 + pitchOffset)
        list("D" netD by1 + 2.0 * pitchOffset + busWidth))
      let((tKey netName busY tBoxes)
        tKey = car(spec)
        netName = cadr(spec)
        busY = caddr(spec)
        tBoxes = groups[tKey]
        when(netName && netName != "" && tBoxes
          let((minX maxX halfW)
            halfW = busWidth / 2.0
            minX = bx0  maxX = bx1
            foreach(tb tBoxes
              let((cx cy)
                cx = (float(caar(tb)) + float(caadr(tb))) / 2.0
                cy = (float(cadar(tb)) + float(cadadr(tb))) / 2.0
                minX = min(minX cx - halfW)
                maxX = max(maxX cx + halfW)
                ; Vertical strap from terminal pin box to horizontal bus bar
                dbCreateRect(cv list(strapLayer "drawing")
                  list(list(cx - halfW min(cy busY - halfW))
                       list(cx + halfW max(cy busY + halfW))))
                when(viaDef && busLayer != strapLayer
                  errset(dbCreateVia(cv viaDef list(cx busY) "R0") nil))))
            ; Horizontal bus bar spanning all strapped fingers
            dbCreateRect(cv list(busLayer "drawing")
              list(list(minX busY - halfW) list(maxX busY + halfW)))
            dbCreateLabel(cv list(busLayer "label") list((minX + maxX) / 2.0 busY)
              netName "centerCenter" "R0" "stick" max(0.08 busWidth * 0.6))
            created = cons(list(tKey netName busY length(tBoxes)) created)))))
    reverse(created)
  )
)

procedure(vhAddGuardRing(cv bbox targetInsts odLayer impLayer m1Layer contLayer
    width enclosure contactSize contactSpace netName)
  let((x0 y0 x1 y1 ox0 oy0 ox1 oy1 w impEnc cSize cStep cx cy nCont)
    w = if(numberp(width) && width > 0 then float(width) else 0.4)
    enclosure = if(numberp(enclosure) && enclosure >= 0 then float(enclosure) else 0.6)
    cSize = if(numberp(contactSize) && contactSize > 0 then float(contactSize) else 0.12)
    cStep = if(numberp(contactSpace) && contactSpace > 0 then float(contactSpace) else 0.32)
    impEnc = 0.16

    cond(
      (bbox && listp(bbox) && length(bbox) == 4
        x0 = float(car(bbox))   y0 = float(cadr(bbox))
        x1 = float(caddr(bbox)) y1 = float(cadddr(bbox)))
      (targetInsts
        foreach(iname targetInsts
          let((inst ib)
            inst = dbFindAnyInstByName(cv iname)
            when(inst && inst~>bBox
              ib = inst~>bBox
              x0 = if(x0 then min(x0 float(caar(ib))) else float(caar(ib)))
              y0 = if(y0 then min(y0 float(cadar(ib))) else float(cadar(ib)))
              x1 = if(x1 then max(x1 float(caadr(ib))) else float(caadr(ib)))
              y1 = if(y1 then max(y1 float(cadadr(ib))) else float(cadadr(ib))))))
        unless(x0 vhFail("E_SANDBOX" "Guard ring target instances not found")))
      (t vhFail("E_SANDBOX" "add_guard_ring requires bbox or instances")))

    ox0 = x0 - enclosure - w  oy0 = y0 - enclosure - w
    ox1 = x1 + enclosure + w  oy1 = y1 + enclosure + w

    ; Draw 4-sided closed ring on OD, M1, and expanded implant frame
    foreach(lyr list(odLayer m1Layer)
      when(lyr && lyr != ""
        dbCreateRect(cv list(lyr "drawing") list(list(ox0 oy0) list(ox1 oy0 + w)))
        dbCreateRect(cv list(lyr "drawing") list(list(ox0 oy1 - w) list(ox1 oy1)))
        dbCreateRect(cv list(lyr "drawing") list(list(ox0 oy0) list(ox0 + w oy1)))
        dbCreateRect(cv list(lyr "drawing") list(list(ox1 - w oy0) list(ox1 oy1)))))

    when(impLayer && impLayer != ""
      dbCreateRect(cv list(impLayer "drawing")
        list(list(ox0 - impEnc oy0 - impEnc) list(ox1 + impEnc oy0 + w + impEnc)))
      dbCreateRect(cv list(impLayer "drawing")
        list(list(ox0 - impEnc oy1 - w - impEnc) list(ox1 + impEnc oy1 + impEnc)))
      dbCreateRect(cv list(impLayer "drawing")
        list(list(ox0 - impEnc oy0 - impEnc) list(ox0 + w + impEnc oy1 + impEnc)))
      dbCreateRect(cv list(impLayer "drawing")
        list(list(ox1 - w - impEnc oy0 - impEnc) list(ox1 + impEnc oy1 + impEnc))))

    ; Contact array along all 4 sides
    nCont = 0
    when(contLayer && contLayer != ""
      let((h)
        h = cSize / 2.0
        cx = ox0 + w / 2.0
        while(cx <= ox1 - w / 2.0 + 1e-6
          dbCreateRect(cv list(contLayer "drawing")
            list(list(cx - h oy0 + w / 2.0 - h) list(cx + h oy0 + w / 2.0 + h)))
          dbCreateRect(cv list(contLayer "drawing")
            list(list(cx - h oy1 - w / 2.0 - h) list(cx + h oy1 - w / 2.0 + h)))
          nCont = nCont + 2
          cx = cx + cStep)
        cy = oy0 + w / 2.0 + cStep
        while(cy <= oy1 - w / 2.0 - cStep + 1e-6
          dbCreateRect(cv list(contLayer "drawing")
            list(list(ox0 + w / 2.0 - h cy - h) list(ox0 + w / 2.0 + h cy + h)))
          dbCreateRect(cv list(contLayer "drawing")
            list(list(ox1 - w / 2.0 - h cy - h) list(ox1 - w / 2.0 + h cy + h)))
          nCont = nCont + 2
          cy = cy + cStep)))

    when(netName && netName != "" && m1Layer && m1Layer != ""
      dbCreateLabel(cv list(m1Layer "label") list((ox0 + ox1) / 2.0 oy0 + w / 2.0)
        netName "centerCenter" "R0" "stick" max(0.1 w * 0.5)))

    list(list(ox0 oy0) list(ox1 oy1) nCont)
  )
)

procedure(vhAddWellTap(cv lib cell view xy count dx dy orient params
    odLayer impLayer m1Layer contLayer wellLayer tapSize netName)
  let((x0 y0 k px py placed sz impEnc cHalf)
    x0 = float(car(xy))
    y0 = float(cadr(xy))
    count = max(1 count)
    dx = float(or(dx 0.0))
    dy = float(or(dy 0.0))
    sz = if(numberp(tapSize) && tapSize > 0 then float(tapSize) else 0.48)
    impEnc = 0.16
    cHalf = 0.06
    for(k 0 count - 1
      px = x0 + k * dx
      py = y0 + k * dy
      if(lib && lib != "" && cell && cell != "" then
        let((tname inst)
          tname = sprintf(nil "WTAP_%d_%d" round(px * 100) k)
          while(dbFindAnyInstByName(cv tname)
            tname = strcat(tname "_x"))
          inst = vhCreateLayoutUnit(cv lib cell or(view "layout") tname list(px py) or(orient "R0") params)
          placed = cons(list(inst~>name inst~>xy) placed))
      else
        when(odLayer && odLayer != ""
          dbCreateRect(cv list(odLayer "drawing") list(list(px py) list(px + sz py + sz))))
        when(m1Layer && m1Layer != ""
          dbCreateRect(cv list(m1Layer "drawing") list(list(px py) list(px + sz py + sz))))
        when(impLayer && impLayer != ""
          dbCreateRect(cv list(impLayer "drawing")
            list(list(px - impEnc py - impEnc) list(px + sz + impEnc py + sz + impEnc))))
        when(wellLayer && wellLayer != ""
          dbCreateRect(cv list(wellLayer "drawing")
            list(list(px - impEnc * 2.0 py - impEnc * 2.0)
                 list(px + sz + impEnc * 2.0 py + sz + impEnc * 2.0))))
        when(contLayer && contLayer != ""
          dbCreateRect(cv list(contLayer "drawing")
            list(list(px + sz / 2.0 - cHalf py + sz / 2.0 - cHalf)
                 list(px + sz / 2.0 + cHalf py + sz / 2.0 + cHalf))))
        when(netName && netName != "" && m1Layer && m1Layer != ""
          dbCreateLabel(cv list(m1Layer "label") list(px + sz / 2.0 py + sz / 2.0)
            netName "centerCenter" "R0" "stick" max(0.08 sz * 0.35)))
        placed = cons(list("tap_shape" list(px py)) placed)))
    reverse(placed)
  )
)

procedure(vhRouteBus(cv segments viaMap netName)
  let((prevLayer prevPt segsCreated viasCreated)
    segsCreated = 0
    viasCreated = 0
    foreach(seg segments
      let((lyr p0 p1 w x0 y0 x1 y1 halfW vd)
        lyr = car(seg)
        p0 = cadr(seg)
        p1 = caddr(seg)
        w = float(or(cadddr(seg) 0.2))
        halfW = w / 2.0
        x0 = float(car(p0))  y0 = float(cadr(p0))
        x1 = float(car(p1))  y1 = float(cadr(p1))
        if(abs(x1 - x0) < 1e-6 || abs(y1 - y0) < 1e-6 then
          dbCreateRect(cv list(lyr "drawing")
            list(list(min(x0 x1) - halfW min(y0 y1) - halfW)
                 list(max(x0 x1) + halfW max(y0 y1) + halfW)))
        else
          dbCreatePath(cv list(lyr "drawing") list(list(x0 y0) list(x1 y1)) w))
        segsCreated = segsCreated + 1
        when(prevLayer && prevLayer != lyr && prevPt
          let((vEntry vName)
            vEntry = car(setof(pair viaMap
              (car(pair) == prevLayer && cadr(pair) == lyr) ||
              (car(pair) == lyr && cadr(pair) == prevLayer)))
            vName = when(vEntry caddr(vEntry))
            vd = vhFindViaDef(cv vName)
            when(vd
              when(car(errset(dbCreateVia(cv vd prevPt "R0") nil))
                viasCreated = viasCreated + 1))))
        when(segsCreated == 1 && netName && netName != ""
          dbCreateLabel(cv list(lyr "label") list((x0 + x1) / 2.0 (y0 + y1) / 2.0)
            netName "centerCenter" "R0" "stick" max(0.08 w * 0.6)))
        prevLayer = lyr
        prevPt = p1))
    list(segsCreated viasCreated)
  )
)

procedure(vhTechConstraints(libName)
  let((dd tf cg rules vias seenVias targetDefs)
    dd = ddGetObj(libName)
    unless(dd
      vhFail("E_SANDBOX" sprintf(nil "Missing library %s" libName)))
    tf = car(errset(techGetTechFile(dd) nil))
    unless(tf
      vhFail("E_SANDBOX" sprintf(nil "No techfile bound to library %s" libName)))
    cg = or(
      car(errset(cstFindConstraintGroupIn(tf "foundry") nil))
      car(errset(cstFindConstraintGroupIn(tf "default") nil)))
    targetDefs = list(
      "minWidth" "minSpacing" "minSameNetSpacing" "minArea"
      "minOppExtension" "minEnclosure" "minExtensionDistance" "viaSpacing")
    rules = nil
    when(cg
      foreach(c cg~>objects
        when(member(c~>defName targetDefs)
          rules = cons(list(c~>defName c~>layers c~>value) rules))))
    vias = nil
    seenVias = makeTable("vhSeenVias" nil)
    foreach(vd tf~>viaDefs
      let((l1 l2 cut key)
        l1 = car(errset(vd~>layer1~>name nil))
        l2 = car(errset(vd~>layer2~>name nil))
        cut = when(listp(vd~>params) car(vd~>params))
        when(stringp(l1) && stringp(l2) && stringp(cut)
          key = sprintf(nil "%s|%s|%s" l1 l2 cut)
          unless(seenVias[key]
            seenVias[key] = t
            vias = cons(list(l1 l2 cut vd~>name) vias)))))
    list(tf~>libName reverse(rules) reverse(vias))
  )
)

procedure(vhCleanLabelText(txt)
  when(stringp(txt) && txt != ""
    let((trimmed)
      trimmed = pcreReplace(pcreCompile("^\\s+|\\s+$") txt "" 0)
      when(trimmed != "" &&
           !pcreMatchp("^&" trimmed) &&
           !pcreMatchp("\\n" trimmed) &&
           !pcreMatchp("\\s" trimmed) &&
           !pcreMatchp("^\\[@" trimmed)
        trimmed)))
)

procedure(vhQueryRegion(lib cell view x1 y1 x2 y2)
  let((already cv ov insts nets layers seenI seenN seenL box fx1 fy1 fx2 fy2)
    unless(ddGetObj(lib cell view)
      vhFail("E_SANDBOX" sprintf(nil "Missing view %s/%s/%s" lib cell view)))
    already = dbFindOpenCellView(ddGetObj(lib) cell view)
    cv = or(already dbOpenCellViewByType(lib cell view nil "r"))
    unless(cv
      vhFail("E_SANDBOX" sprintf(nil "Cannot open %s/%s/%s for region query" lib cell view)))
    fx1 = vhToFloat(x1)  fy1 = vhToFloat(y1)
    fx2 = vhToFloat(x2)  fy2 = vhToFloat(y2)
    box = list(list(min(fx1 fx2) min(fy1 fy2))
               list(max(fx1 fx2) max(fy1 fy2)))
    ov = car(errset(dbGetOverlaps(cv box t 4) nil))
    insts = nil  nets = nil  layers = nil
    seenI = makeTable("vhQRI" nil)
    seenN = makeTable("vhQRN" nil)
    seenL = makeTable("vhQRL" nil)
    foreach(item ov
      let((topObj leafObj isHier nm cellN lyr netN cleanL)
        if(listp(item) then
          isHier = t
          topObj = car(item)
          leafObj = car(last(item))
        else
          isHier = nil
          topObj = item
          leafObj = item)
        when(topObj && member(topObj~>objType list("inst" "mosaic"))
          nm = topObj~>name
          cellN = topObj~>cellName
          when(stringp(nm) && !seenI[nm]
            seenI[nm] = t
            insts = cons(list(nm or(cellN "")) insts))
          foreach(it topObj~>instTerms
            netN = car(errset(it~>net~>name nil))
            when(stringp(netN) && netN != "" && !seenN[netN]
              seenN[netN] = t
              nets = cons(netN nets))))
        when(leafObj
          lyr = car(errset(leafObj~>layerName nil))
          when(stringp(lyr) && lyr != "" && !seenL[lyr]
            seenL[lyr] = t
            layers = cons(lyr layers))
          unless(isHier
            netN = car(errset(leafObj~>net~>name nil))
            when(stringp(netN) && netN != "" && !seenN[netN]
              seenN[netN] = t
              nets = cons(netN nets))
            when(leafObj~>objType == "label"
              cleanL = vhCleanLabelText(car(errset(leafObj~>theLabel nil)))
              when(cleanL && !seenN[cleanL]
                seenN[cleanL] = t
                nets = cons(cleanL nets)))))))
    unless(already
      errset(dbClose(cv) nil))
    list(reverse(insts) reverse(nets) reverse(layers))
  )
)

procedure(vhLayoutPins(lib cell view)
  let((already cv out)
    unless(ddGetObj(lib cell view)
      vhFail("E_SANDBOX" sprintf(nil "Missing view %s/%s/%s" lib cell view)))
    already = dbFindOpenCellView(ddGetObj(lib) cell view)
    cv = or(already dbOpenCellViewByType(lib cell view nil "r"))
    unless(cv
      vhFail("E_SANDBOX" sprintf(nil "Cannot open %s/%s/%s for pin extraction" lib cell view)))
    out = nil
    ; 1. Formal OA terminal pins (exact center of each pin figure)
    foreach(term cv~>terminals
      let((tname)
        tname = term~>name
        when(stringp(tname) && tname != ""
          foreach(pin term~>pins
            foreach(fig pin~>figs
              let((bb lyr cx cy)
                bb = fig~>bBox
                lyr = fig~>layerName
                when(bb && stringp(lyr)
                  cx = (caar(bb) + caadr(bb)) / 2.0
                  cy = (cadar(bb) + cadadr(bb)) / 2.0
                  out = cons(list(tname lyr cx cy "pin") out))))))))
    ; 2. Top-level net-tagged shapes and clean top-level labels on routing/text layers
    foreach(sh cv~>shapes
      let((ot lyr bb cx cy nm cleanL)
        ot = sh~>objType
        lyr = sh~>layerName
        cond(
          (ot == "label" && stringp(lyr)
            cleanL = vhCleanLabelText(sh~>theLabel)
            when(cleanL && sh~>xy
              out = cons(list(cleanL lyr float(car(sh~>xy)) float(cadr(sh~>xy)) "label") out)))
          (stringp(lyr) && sh~>net && stringp(sh~>net~>name) && sh~>net~>name != "" && sh~>bBox
            bb = sh~>bBox
            cx = (caar(bb) + caadr(bb)) / 2.0
            cy = (cadar(bb) + cadadr(bb)) / 2.0
            out = cons(list(sh~>net~>name lyr cx cy "shape") out)))))
    unless(already
      errset(dbClose(cv) nil))
    reverse(out)
  )
)

procedure(vhApplyRoutedWires(lib cell view routeSpecs replaceExisting keepLabels)
  let((cv routedSet createdWires createdLabels)
    vhAssertClosed(lib cell view)
    cv = vhWritable(lib cell view)
    routedSet = makeTable("vhRoutedNets" nil)
    createdWires = 0
    createdLabels = 0
    unwindProtect(
      progn(
        foreach(spec routeSpecs
          when(stringp(car(spec))
            routedSet[car(spec)] = t))
        when(replaceExisting
          foreach(sh copy(cv~>shapes)
            let((nname lyr)
              lyr = sh~>layerName
              nname = cond(
                (sh~>net && stringp(sh~>net~>name) sh~>net~>name)
                (sh~>objType == "label" && stringp(sh~>theLabel) sh~>theLabel)
                (t nil))
              when(nname && routedSet[nname] && (lyr == "wire" || lyr == "wireLabel")
                errset(dbDeleteObject(sh) nil)))))
        foreach(spec routeSpecs
          let((netName segs labelXy lastWire)
            netName = car(spec)
            segs = cadr(spec)
            labelXy = caddr(spec)
            lastWire = nil
            foreach(seg segs
              let((pts wRes)
                pts = foreach(mapcar pt seg list(vhToFloat(car(pt)) vhToFloat(cadr(pt))))
                when(length(pts) >= 2
                  wRes = car(errset(schCreateWire(cv "draw" "full" pts 0.0625 0.0625 0.0) nil))
                  when(wRes
                    createdWires = createdWires + 1
                    lastWire = if(listp(wRes) car(wRes) wRes)))))
            when(keepLabels && labelXy && length(labelXy) == 2 && stringp(netName)
              let((lpt lRes)
                lpt = list(vhToFloat(car(labelXy)) vhToFloat(cadr(labelXy)))
                lRes = when(lastWire
                  car(errset(schCreateWireLabel(cv lastWire lpt netName "centerCenter" "R0" "stick" 0.0625 nil) nil)))
                unless(lRes
                  lRes = car(errset(dbCreateLabel(cv list("wire" "label") lpt netName "centerCenter" "R0" "stick" 0.0625) nil)))
                when(lRes
                  createdLabels = createdLabels + 1)))))
        vhCheck(cv)
        unless(dbSave(cv)
          vhFail("E_CDF_VERIFY" "dbSave failed after auto_route"))
        list(lib cell view dbGetCellViewCounter(cv) createdWires createdLabels)
      )
      vhRelease(cv))
  )
)

; ---- Deep-Water Analog Layout & Hierarchy Helpers (Pillars 1-3) ----

procedure(vhSnapGrid(v @optional (grid 0.005))
  float(round(vhToFloat(v) / grid)) * grid
)

procedure(vhLayoutTerminals(lib cell view)
  let((cv instRows pinRows)
    cv = vhOpenRead(lib cell view)
    unwindProtect(
      progn(
        foreach(inst cv~>instances
          let((master xform tRows mRows isBlock pRows)
            master = inst~>master
            xform = inst~>transform
            isBlock = !vhIsLeafMaster(inst~>libName inst~>cellName)
            when(master
              foreach(term master~>terminals
                let((pBoxes pLayer)
                  foreach(pin term~>pins
                    when(pin~>fig && pin~>fig~>bBox
                      pLayer = pin~>fig~>layerName
                      pBoxes = cons(
                        list(pin~>fig~>layerName pin~>fig~>purpose
                             dbTransformBBox(pin~>fig~>bBox xform))
                        pBoxes)))
                  tRows = cons(list(term~>name term~>direction reverse(pBoxes)) tRows)))
              foreach(sh master~>shapes
                when(sh~>purpose == "drawing" && sh~>bBox
                     && member(sh~>layerName '("M1" "M2" "M3" "MET1" "MET2" "MET3" "metal1" "metal2" "metal3"))
                  let((nname)
                    nname = when(sh~>net sh~>net~>name)
                    when(nname && nname != ""
                      mRows = cons(
                        list(nname sh~>layerName dbTransformBBox(sh~>bBox xform))
                        mRows))))))
            foreach(p inst~>prop
              when(p~>value != nil && p~>value != ""
                   && member(p~>name '("w" "l" "wf" "fingers" "nf" "m" "segments" "leftDummyPoly" "rightDummyPoly"))
                pRows = cons(list(p~>name p~>value) pRows)))
            instRows = cons(
              list(inst~>name inst~>libName inst~>cellName inst~>viewName
                   inst~>xy inst~>orient inst~>bBox isBlock
                   reverse(tRows) reverse(mRows) reverse(pRows))
              instRows)))
        foreach(term cv~>terminals
          let((pBoxes)
            foreach(pin term~>pins
              when(pin~>fig && pin~>fig~>bBox
                pBoxes = cons(list(pin~>fig~>layerName pin~>fig~>purpose pin~>fig~>bBox) pBoxes)))
            pinRows = cons(list(term~>name term~>direction reverse(pBoxes)) pinRows)))
        list(lib cell view cv~>bBox reverse(instRows) reverse(pinRows))
      )
      dbClose(cv))
  )
)

procedure(vhLayoutObstacles(lib cell view skipNets)
  let((cv skipTbl shapeRows viaRows)
    skipTbl = makeTable("vhSkipObs" nil)
    foreach(sn skipNets
      when(stringp(sn) skipTbl[sn] = t))
    cv = vhOpenRead(lib cell view)
    unwindProtect(
      progn(
        foreach(sh cv~>shapes
          when(sh~>purpose == "drawing" && sh~>bBox
               && member(sh~>layerName '("M1" "M2" "M3" "M4" "MET1" "MET2" "MET3" "MET4"))
            let((rp rnet)
              rp = dbGetPropByName(sh "vhRouteNet")
              rnet = when(rp rp~>value)
              unless(rnet && skipTbl[rnet]
                shapeRows = cons(list(sh~>layerName sh~>bBox rnet) shapeRows)))))
        foreach(v cv~>vias
          when(v~>bBox
            let((rp rnet vname)
              rp = dbGetPropByName(v "vhRouteNet")
              rnet = when(rp rp~>value)
              vname = when(v~>viaHeader v~>viaHeader~>viaDefName)
              unless(rnet && skipTbl[rnet]
                viaRows = cons(list(vname v~>origin v~>bBox rnet) viaRows)))))
        list(cv~>bBox reverse(shapeRows) reverse(viaRows))
      )
      dbClose(cv))
  )
)

procedure(vhAddViaGuardRing(cv bbox targetInsts viaName rows viaPitch enclosure
    sides wellLayer wellEnc netName tagName)
  let((vd x0 y0 x1 y1 rx0 ry0 rx1 ry1 cx cy nRows pitch enc
       doTop doBot doLeft doRight hCols vRows created sampleVia
       layerHalfW wellPad tag)
    vd = vhFindViaDef(cv viaName)
    unless(vd vhFail("E_SANDBOX" sprintf(nil "Guard ring viaDef not found: %s" viaName)))
    nRows = max(1 if(numberp(rows) rows 3))
    pitch = if(numberp(viaPitch) && viaPitch > 0 then float(viaPitch) else 0.20)
    enc = if(numberp(enclosure) && enclosure >= 0 then float(enclosure) else 1.2)
    wellPad = if(numberp(wellEnc) && wellEnc >= 0 then float(wellEnc) else 0.80)
    tag = if(stringp(tagName) && tagName != "" then tagName else viaName)

    cond(
      (bbox && listp(bbox) && length(bbox) == 4
        x0 = vhToFloat(car(bbox))   y0 = vhToFloat(cadr(bbox))
        x1 = vhToFloat(caddr(bbox)) y1 = vhToFloat(cadddr(bbox)))
      (targetInsts
        foreach(iname targetInsts
          let((inst ib)
            inst = dbFindAnyInstByName(cv iname)
            when(inst && inst~>bBox
              ib = inst~>bBox
              x0 = if(x0 then min(x0 vhToFloat(caar(ib))) else vhToFloat(caar(ib)))
              y0 = if(y0 then min(y0 vhToFloat(cadar(ib))) else vhToFloat(cadar(ib)))
              x1 = if(x1 then max(x1 vhToFloat(caadr(ib))) else vhToFloat(caadr(ib)))
              y1 = if(y1 then max(y1 vhToFloat(cadadr(ib))) else vhToFloat(cadadr(ib))))))
        unless(x0 vhFail("E_SANDBOX" "Guard ring target instances not found")))
      (t vhFail("E_SANDBOX" "add_guard_ring requires bbox or instances")))

    ; Centerlines of the 4 ring rails on 5nm grid
    rx0 = vhSnapGrid(x0 - enc)
    ry0 = vhSnapGrid(y0 - enc)
    rx1 = vhSnapGrid(x1 + enc)
    ry1 = vhSnapGrid(y1 + enc)
    cx = vhSnapGrid((rx0 + rx1) / 2.0)
    cy = vhSnapGrid((ry0 + ry1) / 2.0)

    doTop   = if(sides then member("top" sides) != nil else t)
    doBot   = if(sides then member("bottom" sides) != nil else t)
    doLeft  = if(sides then member("left" sides) != nil else t)
    doRight = if(sides then member("right" sides) != nil else t)

    hCols = max(nRows fix((rx1 - rx0) / pitch) + nRows)
    vRows = max(nRows fix((ry1 - ry0 - float(nRows) * pitch - 0.04) / pitch))
    created = nil

    ; Optional enclosing well layer (e.g. NW)
    when(stringp(wellLayer) && wellLayer != ""
      let((wr)
        wr = dbCreateRect(cv list(wellLayer "drawing")
          list(list(vhSnapGrid(rx0 - wellPad) vhSnapGrid(ry0 - wellPad))
               list(vhSnapGrid(rx1 + wellPad) vhSnapGrid(ry1 + wellPad))))
        when(wr dbReplaceProp(wr "vhGuardRing" "string" tag))))

    when(doBot
      let((v)
        v = dbCreateVia(cv vd list(cx ry0) "R0"
              list(list("cutRows" nRows) list("cutColumns" hCols)))
        when(v dbReplaceProp(v "vhGuardRing" "string" tag) created = cons(v created))))
    when(doTop
      let((v)
        v = dbCreateVia(cv vd list(cx ry1) "R0"
              list(list("cutRows" nRows) list("cutColumns" hCols)))
        when(v dbReplaceProp(v "vhGuardRing" "string" tag) created = cons(v created))))
    when(doLeft
      let((v)
        v = dbCreateVia(cv vd list(rx0 cy) "R0"
              list(list("cutRows" vRows) list("cutColumns" nRows)))
        when(v dbReplaceProp(v "vhGuardRing" "string" tag) created = cons(v created))))
    when(doRight
      let((v)
        v = dbCreateVia(cv vd list(rx1 cy) "R0"
              list(list("cutRows" vRows) list("cutColumns" nRows)))
        when(v dbReplaceProp(v "vhGuardRing" "string" tag) created = cons(v created))))

    ; Introspect actual via master layers to draw seamless notch-free corner-bridging frames (100% PDK-agnostic)
    layerHalfW = makeTable("vhGrHw" nil)
    sampleVia = car(created)
    when(sampleVia
      let((mShapes isHoriz)
        isHoriz = (caadr(sampleVia~>bBox) - caar(sampleVia~>bBox)) >= (cadadr(sampleVia~>bBox) - cadar(sampleVia~>bBox))
        mShapes = car(errset(sampleVia~>viaHeader~>master~>shapes nil))
        foreach(ms mShapes
          when(ms~>purpose == "drawing" && ms~>bBox
               && !member(ms~>layerName '("CO" "CONT" "VIA" "VIA1" "VIA2" "VIA3" "VIA4" "VIA5" "VIA6" "NW" "NWELL" "PW" "PWELL" "DNW"))
            let((ln bb span hw prev)
              ln = ms~>layerName
              bb = ms~>bBox
              span = if(isHoriz then (cadadr(bb) - cadar(bb)) else (caadr(bb) - caar(bb)))
              hw = vhSnapGrid(span / 2.0 + 0.015)
              prev = layerHalfW[ln]
              when(!prev || hw > prev
                layerHalfW[ln] = hw))))))
    ; Guarantee M1 and OD are always bridged even on virtual stdVias without master~>shapes
    unless(layerHalfW["M1"]
      layerHalfW["M1"] = vhSnapGrid(float(nRows) * pitch / 2.0))
    unless(layerHalfW["OD"]
      layerHalfW["OD"] = vhSnapGrid(float(nRows) * pitch / 2.0))

    foreach(ln layerHalfW
      let((hw r)
        hw = layerHalfW[ln]
        when(doBot
          r = dbCreateRect(cv list(ln "drawing")
            list(list(vhSnapGrid(rx0 - hw) vhSnapGrid(ry0 - hw))
                 list(vhSnapGrid(rx1 + hw) vhSnapGrid(ry0 + hw))))
          when(r dbReplaceProp(r "vhGuardRing" "string" tag)))
        when(doTop
          r = dbCreateRect(cv list(ln "drawing")
            list(list(vhSnapGrid(rx0 - hw) vhSnapGrid(ry1 - hw))
                 list(vhSnapGrid(rx1 + hw) vhSnapGrid(ry1 + hw))))
          when(r dbReplaceProp(r "vhGuardRing" "string" tag)))
        when(doLeft
          r = dbCreateRect(cv list(ln "drawing")
            list(list(vhSnapGrid(rx0 - hw) vhSnapGrid(ry0 - hw))
                 list(vhSnapGrid(rx0 + hw) vhSnapGrid(ry1 + hw))))
          when(r dbReplaceProp(r "vhGuardRing" "string" tag)))
        when(doRight
          r = dbCreateRect(cv list(ln "drawing")
            list(list(vhSnapGrid(rx1 - hw) vhSnapGrid(ry0 - hw))
                 list(vhSnapGrid(rx1 + hw) vhSnapGrid(ry1 + hw))))
          when(r dbReplaceProp(r "vhGuardRing" "string" tag)))))

    when(stringp(netName) && netName != ""
      dbCreateLabel(cv list("M1" "label") list(cx if(doBot ry0 ry1))
        netName "centerCenter" "R0" "stick" 0.25))

    list(list(rx0 ry0) list(rx1 ry1) length(created))
  )
)

procedure(vhInstActiveBBox(inst)
  let((master xform x0 y0 x1 y1)
    master = inst~>master
    xform = inst~>transform
    when(master
      foreach(sh master~>shapes
        when(sh~>purpose == "drawing" && sh~>bBox
             && member(sh~>layerName '("OD" "DIFF" "ACTIVE" "diff" "od"))
          let((tb)
            tb = dbTransformBBox(sh~>bBox xform)
            x0 = if(x0 then min(x0 vhToFloat(caar(tb))) else vhToFloat(caar(tb)))
            y0 = if(y0 then min(y0 vhToFloat(cadar(tb))) else vhToFloat(cadar(tb)))
            x1 = if(x1 then max(x1 vhToFloat(caadr(tb))) else vhToFloat(caadr(tb)))
            y1 = if(y1 then max(y1 vhToFloat(cadadr(tb))) else vhToFloat(cadadr(tb)))))))
    if(x0 then list(list(x0 y0) list(x1 y1)) else inst~>bBox)
  )
)

procedure(vhAbutRow(cv instNames gap alignMode symAxis shareDiffusion)
  let((insts curX refY bb ox oy dx dy totalX0 totalX1 shiftX)
    foreach(nm instNames
      let((i)
        i = dbFindAnyInstByName(cv nm)
        unless(i vhFail("E_SANDBOX" sprintf(nil "abut_row instance not found: %s" nm)))
        insts = cons(i insts)))
    insts = reverse(insts)
    when(insts
      bb = if(shareDiffusion then vhInstActiveBBox(car(insts)) else car(insts)~>bBox)
      curX = vhToFloat(caar(bb))
      refY = if(alignMode == "center"
               then (vhToFloat(cadar(bb)) + vhToFloat(cadadr(bb))) / 2.0
               else vhToFloat(cadar(bb)))
      foreach(i insts
        let((ib ix0 iy0 ix1 iy1 targetY)
          ib = if(shareDiffusion then vhInstActiveBBox(i) else i~>bBox)
          ix0 = vhToFloat(caar(ib))
          iy0 = vhToFloat(cadar(ib))
          ix1 = vhToFloat(caadr(ib))
          iy1 = vhToFloat(cadadr(ib))
          dx = vhSnapGrid(curX - ix0)
          targetY = if(alignMode == "center" then (iy0 + iy1) / 2.0 else iy0)
          dy = vhSnapGrid(refY - targetY)
          ox = vhToFloat(car(i~>xy))
          oy = vhToFloat(cadr(i~>xy))
          i~>xy = list(vhSnapGrid(ox + dx) vhSnapGrid(oy + dy))
          curX = vhSnapGrid(curX + (ix1 - ix0) + vhToFloat(gap))))
      when(numberp(symAxis)
        foreach(i insts
          let((ib)
            ib = i~>bBox
            totalX0 = if(totalX0 then min(totalX0 vhToFloat(caar(ib))) else vhToFloat(caar(ib)))
            totalX1 = if(totalX1 then max(totalX1 vhToFloat(caadr(ib))) else vhToFloat(caadr(ib)))))
        shiftX = vhSnapGrid(vhToFloat(symAxis) - (totalX0 + totalX1) / 2.0)
        when(abs(shiftX) >= 0.005
          foreach(i insts
            i~>xy = list(vhSnapGrid(vhToFloat(car(i~>xy)) + shiftX) vhToFloat(cadr(i~>xy)))))))
    length(insts)
  )
)

procedure(vhPlaceBlockAligned(cv lib cell view name refInstName side gap orient)
  let((master refInst inst rbb ibb dx dy g ori)
    ori = if(stringp(orient) && orient != "" then orient else "R0")
    g = vhToFloat(or(gap 2.0))
    master = dbOpenCellViewByType(lib cell view "" "r")
    unless(master vhFail("E_SANDBOX" sprintf(nil "Cannot open block master %s/%s/%s" lib cell view)))
    unwindProtect(
      progn(
        inst = dbCreateInst(cv master name list(0.0 0.0) ori 1)
        unless(inst vhFail("E_SKILL" sprintf(nil "dbCreateInst failed for block %s" name)))
        when(stringp(refInstName) && refInstName != ""
          refInst = dbFindAnyInstByName(cv refInstName)
          unless(refInst vhFail("E_SANDBOX" sprintf(nil "Reference block not found: %s" refInstName)))
          rbb = refInst~>bBox
          ibb = inst~>bBox
          cond(
            (side == "right"
              dx = vhSnapGrid(vhToFloat(caadr(rbb)) + g - vhToFloat(caar(ibb)))
              dy = vhSnapGrid(vhToFloat(cadar(rbb)) - vhToFloat(cadar(ibb))))
            (side == "left"
              dx = vhSnapGrid(vhToFloat(caar(rbb)) - g - vhToFloat(caadr(ibb)))
              dy = vhSnapGrid(vhToFloat(cadar(rbb)) - vhToFloat(cadar(ibb))))
            (side == "top"
              dx = vhSnapGrid(vhToFloat(caar(rbb)) - vhToFloat(caar(ibb)))
              dy = vhSnapGrid(vhToFloat(cadadr(rbb)) + g - vhToFloat(cadar(ibb))))
            (side == "bottom"
              dx = vhSnapGrid(vhToFloat(caar(rbb)) - vhToFloat(caar(ibb)))
              dy = vhSnapGrid(vhToFloat(cadar(rbb)) - g - vhToFloat(cadadr(ibb))))
            (t dx = 0.0 dy = 0.0))
          inst~>xy = list(dx dy))
        list(inst~>name inst~>xy inst~>bBox)
      )
      dbClose(master))
  )
)

procedure(vhRipupNets(cv netNames)
  let((tbl delShapes delVias)
    tbl = makeTable("vhRip" nil)
    foreach(nm netNames
      when(stringp(nm) tbl[nm] = t))
    delShapes = 0
    delVias = 0
    foreach(sh copy(cv~>shapes)
      let((rp)
        rp = dbGetPropByName(sh "vhRouteNet")
        when(rp && tbl[rp~>value]
          errset(dbDeleteObject(sh) nil)
          delShapes = delShapes + 1)))
    foreach(v copy(cv~>vias)
      let((rp)
        rp = dbGetPropByName(v "vhRouteNet")
        when(rp && tbl[rp~>value]
          errset(dbDeleteObject(v) nil)
          delVias = delVias + 1)))
    list(delShapes delVias)
  )
)

procedure(vhApplyLayoutRoutes(lib cell view routeOps)
  let((cv nRects nVias)
    cv = vhWritable(lib cell view)
    nRects = 0
    nVias = 0
    unwindProtect(
      progn(
        foreach(op routeOps
          let((kind)
            kind = car(op)
            cond(
              (kind == "rect"
                let((lyr purp bb netTag r)
                  lyr = nth(1 op)
                  purp = nth(2 op)
                  bb = nth(3 op)
                  netTag = nth(4 op)
                  r = dbCreateRect(cv list(lyr purp)
                        list(list(vhToFloat(nth(0 bb)) vhToFloat(nth(1 bb)))
                             list(vhToFloat(nth(2 bb)) vhToFloat(nth(3 bb)))))
                  when(r
                    when(stringp(netTag) && netTag != ""
                      dbReplaceProp(r "vhRouteNet" "string" netTag))
                    nRects = nRects + 1)))
              (kind == "via"
                let((vname xy rows cols netTag vd v)
                  vname = nth(1 op)
                  xy = nth(2 op)
                  rows = nth(3 op)
                  cols = nth(4 op)
                  netTag = nth(5 op)
                  vd = vhFindViaDef(cv vname)
                  unless(vd vhFail("E_SANDBOX" sprintf(nil "ViaDef not found: %s" vname)))
                  v = dbCreateVia(cv vd list(vhToFloat(car(xy)) vhToFloat(cadr(xy))) "R0"
                        list(list("cutRows" rows) list("cutColumns" cols)))
                  when(v
                    when(stringp(netTag) && netTag != ""
                      dbReplaceProp(v "vhRouteNet" "string" netTag))
                    nVias = nVias + 1)))
              (kind == "pin"
                let((pname pdir lyr purp lpurp bb lh cx cy net term fig)
                  pname = nth(1 op)
                  pdir = nth(2 op)
                  lyr = nth(3 op)
                  purp = nth(4 op)
                  lpurp = nth(5 op)
                  bb = nth(6 op)
                  lh = vhToFloat(nth(7 op))
                  cx = (vhToFloat(nth(0 bb)) + vhToFloat(nth(2 bb))) / 2.0
                  cy = (vhToFloat(nth(1 bb)) + vhToFloat(nth(3 bb))) / 2.0
                  net = dbMakeNet(cv pname)
                  term = or(dbFindTermByName(cv pname) dbCreateTerm(net pname pdir))
                  fig = dbCreateRect(cv list(lyr purp)
                          list(list(vhToFloat(nth(0 bb)) vhToFloat(nth(1 bb)))
                               list(vhToFloat(nth(2 bb)) vhToFloat(nth(3 bb)))))
                  when(fig
                    dbCreatePin(net fig pname)
                    dbCreateLabel(cv list(lyr lpurp) list(cx cy) pname "centerCenter" "R0" "stick" lh)
                    nRects = nRects + 1))))))
        unless(dbSave(cv)
          vhFail("E_CDF_VERIFY" "dbSave failed after layout_route"))
        list(lib cell view dbGetCellViewCounter(cv) nRects nVias)
      )
      vhRelease(cv))
  )
)

procedure(vhEcoUpdateInst(cv instName pcellUpdates)
  let((inst ilib icell iview xy ori merged pList newInst)
    inst = dbFindAnyInstByName(cv instName)
    unless(inst vhFail("E_SANDBOX" sprintf(nil "ECO instance not found: %s" instName)))
    ilib = inst~>libName
    icell = inst~>cellName
    iview = inst~>viewName
    xy = inst~>xy
    ori = inst~>orient
    merged = makeTable("vhEcoP" nil)
    foreach(p inst~>prop
      when(stringp(p~>name) && !rexMatchp("^vh" p~>name)
        merged[p~>name] = list(p~>valueType p~>value)))
    foreach(pair pcellUpdates
      let((pk pv)
        pk = car(pair)
        pv = cadr(pair)
        merged[pk] = list("string" pv)))
    foreach(k merged
      let((entry vtype vval)
        entry = merged[k]
        vtype = car(entry)
        vval = cadr(entry)
        cond(
          (vtype == "string" && stringp(vval)
            pList = cons(list(k "string" vval) pList))
          (vtype == "int" && fixp(vval)
            pList = cons(list(k "int" vval) pList))
          (vtype == "float" && numberp(vval)
            pList = cons(list(k "float" float(vval)) pList))
          (vtype == "boolean"
            pList = cons(list(k "boolean" if(vval t nil)) pList)))))
    dbDeleteObject(inst)
    newInst = dbCreateParamInstByMasterName(cv ilib icell iview instName xy ori 1 pList)
    unless(newInst vhFail("E_SKILL" sprintf(nil "ECO recreate failed for %s" instName)))
    list(newInst~>name newInst~>xy newInst~>bBox)
  )
)

; --- Interactive Design Review Helpers (Selection, Non-Destructive Highlight, Cross-Probe, Rich Region) ---

procedure(vhReadInstKeyParams(inst)
  let((keys cdf out seen)
    keys = list("w" "wf" "fw" "l" "fingers" "nf" "m" "r" "c" "vdc" "idc" "ac" "model")
    seen = makeTable("vhKeyP" nil)
    out = nil
    cdf = car(errset(cdfGetInstCDF(inst) nil))
    when(cdf
      foreach(p cdf~>parameters
        let((pn pv)
          pn = p~>name
          when(stringp(pn) && member(pn keys) && !seen[pn]
            pv = p~>value
            when(pv && pv != "" && (!stringp(pv) || pv != "nil")
              seen[pn] = t
              out = cons(list(pn if(stringp(pv) pv sprintf(nil "%L" pv))) out))))))
    foreach(p inst~>prop
      let((pn pv)
        pn = p~>name
        when(stringp(pn) && member(pn keys) && !seen[pn]
          pv = p~>value
          when(pv && pv != ""
            seen[pn] = t
            out = cons(list(pn if(stringp(pv) pv sprintf(nil "%L" pv))) out)))))
    reverse(out)
  )
)

procedure(vhGetSelection()
  let((win cv viewBBox sel items count)
    if(!vhGuiActive() then nil
    else
      win = car(errset(hiGetCurrentWindow() nil))
      unless(vhValidWin(win) && car(errset(geGetEditCellView(win) nil))
        win = cond(
          (vhValidWin(vhPreviewWin) && car(errset(geGetEditCellView(vhPreviewWin) nil)) vhPreviewWin)
          (car(vhGraphicWindows()))
          (t nil)))
      if(!vhValidWin(win) then nil
      else
        cv = car(errset(geGetEditCellView(win) nil))
        if(!cv then nil
        else
          viewBBox = car(errset(hiGetViewBBox(win) nil))
          sel = car(errset(geGetSelSet(win) nil))
          items = nil
          count = 0
          foreach(obj sel
            when(count < 80
              count = count + 1
              let((ot nm ilib icell ori xy bb netN lyr purp lbl schInst terms params)
                ot = or(car(errset(obj~>objType nil)) "")
                nm = or(car(errset(obj~>name nil)) "")
                ilib = or(car(errset(obj~>libName nil)) "")
                icell = or(car(errset(obj~>cellName nil)) "")
                ori = or(car(errset(obj~>orient nil)) "")
                xy = car(errset(obj~>xy nil))
                bb = car(errset(obj~>bBox nil))
                netN = or(
                  car(errset(obj~>net~>name nil))
                  car(errset(obj~>vhRouteNet nil))
                  "")
                lyr = or(car(errset(obj~>layerName nil)) "")
                purp = or(car(errset(obj~>purpose nil)) "")
                lbl = if(ot == "label" then or(car(errset(obj~>theLabel nil)) "") else "")
                schInst = or(car(errset(obj~>vhSchInst nil)) "")
                terms = when(member(ot list("inst" "mosaic"))
                  foreach(mapcar it car(errset(obj~>instTerms nil))
                    list(it~>name or(car(errset(it~>net~>name nil)) ""))))
                params = when(ot == "inst" vhReadInstKeyParams(obj))
                items = cons(
                  list(ot nm ilib icell ori xy bb netN lyr purp lbl schInst terms params)
                  items))))
          list(cv~>libName cv~>cellName cv~>viewName cv~>cellViewType viewBBox reverse(items))))))
  )
)

procedure(vhHighlightLpp(color)
  let((c)
    c = lowerCase(or(color "cyan"))
    cond(
      (member(c list("cyan" "blue")) list("hilite" "drawing3"))
      (member(c list("amber" "orange" "yellow")) list("hilite" "drawing4"))
      (c == "green" list("hilite" "drawing5"))
      (member(c list("magenta" "purple")) list("hilite" "drawing1"))
      (member(c list("red" "pink")) list("hilite" "drawing9"))
      (t list("hilite" "drawing3"))
    )
  )
)

procedure(vhMatchInstSplit(instName target)
  let((tLen iLen ch)
    if(!stringp(instName) || !stringp(target) then nil
    else
      tLen = strlen(target)
      iLen = strlen(instName)
      cond(
        (instName == target t)
        (iLen > tLen + 1 && substring(instName 1 tLen) == target
          ch = substring(instName tLen + 1 1)
          member(ch list("_" ".")))
        (t nil)))
  )
)

procedure(vhClearHighlight(lib cell view)
  let((k oldSets win)
    unless(boundp('vhHilightSets)
      vhHilightSets = makeTable("vhHilightSets" nil))
    k = sprintf(nil "%s/%s/%s" lib cell view)
    oldSets = vhHilightSets[k]
    when(listp(oldSets)
      foreach(hs oldSets
        errset(geDeleteHilightSet(hs) nil)))
    vhHilightSets[k] = nil
    when(vhGuiActive()
      win = vhFindWin(lib cell view)
      when(vhValidWin(win)
        errset(hiRedraw(win) nil)))
    list(lib cell view t)
  )
)

procedure(vhHighlight(lib cell view items clearFirst zoomToFit)
  let((already cv win existing vt opened k hsTable hsList resolved totalMatched
       ux1 uy1 ux2 uy2 hasUnion pad)
    unless(ddGetObj(lib cell view)
      vhFail("E_SANDBOX" sprintf(nil "Missing view %s/%s/%s" lib cell view)))
    unless(boundp('vhHilightSets)
      vhHilightSets = makeTable("vhHilightSets" nil))
    k = sprintf(nil "%s/%s/%s" lib cell view)
    when(clearFirst
      vhClearHighlight(lib cell view))
    win = nil
    when(vhGuiActive()
      existing = vhFindWin(lib cell view)
      vt = vhViewType(lib cell view)
      cond(
        (existing win = existing)
        (vhValidWin(vhPreviewWin)
          opened = car(errset(
            geOpen(?window vhPreviewWin ?lib lib ?cell cell ?view view ?viewType vt ?mode "r") nil))
          win = cond(
            (vhValidWin(opened) opened)
            (vhFindWin(lib cell view))
            (vhValidWin(vhPreviewWin) vhPreviewWin)
            (t nil)))
        (t
          opened = car(errset(
            geOpen(?lib lib ?cell cell ?view view ?viewType vt ?mode "r") nil))
          win = cond(
            (vhValidWin(opened) opened)
            (vhFindWin(lib cell view))
            (t nil))))
      when(vhValidWin(win)
        vhPreviewWin = win
        cv = car(errset(geGetEditCellView(win) nil))))
    already = or(cv dbFindOpenCellView(ddGetObj(lib) cell view))
    cv = or(cv already dbOpenCellViewByType(lib cell view nil "r"))
    unless(cv
      vhFail("E_SANDBOX" sprintf(nil "Cannot open %s/%s/%s for highlight" lib cell view)))
    hsTable = makeTable("vhHsByColor" nil)
    hsList = if(listp(vhHilightSets[k]) then vhHilightSets[k] else nil)
    resolved = nil
    totalMatched = 0
    hasUnion = nil
    ux1 = 0.0  uy1 = 0.0  ux2 = 0.0  uy2 = 0.0
    foreach(item items
      let((kind target bbox color label lpp hs boxes names bx1 by1 bx2 by2 cx cy lh)
        kind = lowerCase(or(nth(0 item) "inst"))
        target = or(nth(1 item) "")
        bbox = nth(2 item)
        color = lowerCase(or(nth(3 item) "cyan"))
        label = or(nth(4 item) "")
        lpp = vhHighlightLpp(color)
        hs = hsTable[color]
        when(!hs && vhGuiActive()
          hs = car(errset(geCreateHilightSet(cv lpp nil) nil))
          unless(hs
            hs = car(errset(geCreateHilightSet(cv list("hilite" "drawing") nil) nil)))
          when(hs
            hs~>enable = t
            errset(hs~>thickLine = t nil)
            hsTable[color] = hs
            hsList = cons(hs hsList)))
        boxes = nil
        names = nil
        cond(
          (kind == "inst" && target != ""
            let((exact)
              exact = dbFindAnyInstByName(cv target)
              when(exact
                names = cons(exact~>name names)
                when(exact~>bBox
                  boxes = cons(exact~>bBox boxes)
                  when(hs
                    errset(geAddHilightRectangle(hs
                      list(list(caar(exact~>bBox) - 0.15 cadar(exact~>bBox) - 0.15)
                           list(caadr(exact~>bBox) + 0.15 cadadr(exact~>bBox) + 0.15))) nil)))
                when(hs errset(geAddHilightFig(hs exact t) nil)))
              foreach(inst cv~>instances
                when(inst != exact
                  let((sProp)
                    sProp = car(errset(inst~>vhSchInst nil))
                    when((stringp(sProp) && sProp == target) || vhMatchInstSplit(inst~>name target)
                      names = cons(inst~>name names)
                      when(inst~>bBox
                        boxes = cons(inst~>bBox boxes)
                        when(hs
                          errset(geAddHilightRectangle(hs
                            list(list(caar(inst~>bBox) - 0.15 cadar(inst~>bBox) - 0.15)
                                 list(caadr(inst~>bBox) + 0.15 cadadr(inst~>bBox) + 0.15))) nil)))
                      when(hs errset(geAddHilightFig(hs inst t) nil))))))))
          (kind == "net" && target != ""
            let((net seenFig)
              seenFig = makeTable("vhNF" nil)
              net = dbFindNetByName(cv target)
              when(net
                foreach(fig net~>figs
                  when(fig && !seenFig[fig]
                    seenFig[fig] = t
                    when(fig~>bBox boxes = cons(fig~>bBox boxes))
                    when(hs errset(geAddHilightFig(hs fig t) nil))))
                foreach(pin net~>pins
                  let((pf)
                    pf = car(errset(pin~>fig nil))
                    when(pf && !seenFig[pf]
                      seenFig[pf] = t
                      when(pf~>bBox boxes = cons(pf~>bBox boxes))
                      when(hs errset(geAddHilightFig(hs pf t) nil))))))
              foreach(sh cv~>shapes
                let((rn sn)
                  rn = car(errset(sh~>vhRouteNet nil))
                  sn = car(errset(sh~>net~>name nil))
                  when(((stringp(rn) && rn == target) || (stringp(sn) && sn == target)) && !seenFig[sh]
                    seenFig[sh] = t
                    when(sh~>bBox boxes = cons(sh~>bBox boxes))
                    when(hs errset(geAddHilightFig(hs sh t) nil)))))
              when(boxes names = list(target))))
          (kind == "bbox" && listp(bbox) && length(bbox) == 4
            let((x1 y1 x2 y2 rectBox)
              x1 = vhToFloat(nth(0 bbox))
              y1 = vhToFloat(nth(1 bbox))
              x2 = vhToFloat(nth(2 bbox))
              y2 = vhToFloat(nth(3 bbox))
              rectBox = list(list(min(x1 x2) min(y1 y2)) list(max(x1 x2) max(y1 y2)))
              boxes = list(rectBox)
              names = list(if(label != "" label "region"))
              when(hs errset(geAddHilightRectangle(hs rectBox) nil)))))
        ; Compute union bbox for this item + global zoom union and optional label
        when(boxes
          totalMatched = totalMatched + length(boxes)
          bx1 = caar(car(boxes))  by1 = cadar(car(boxes))
          bx2 = caadr(car(boxes)) by2 = cadadr(car(boxes))
          foreach(b boxes
            bx1 = min(bx1 caar(b))   by1 = min(by1 cadar(b))
            bx2 = max(bx2 caadr(b))  by2 = max(by2 cadadr(b)))
          if(!hasUnion then
            hasUnion = t
            ux1 = bx1  uy1 = by1  ux2 = bx2  uy2 = by2
          else
            ux1 = min(ux1 bx1)  uy1 = min(uy1 by1)
            ux2 = max(ux2 bx2)  uy2 = max(uy2 by2))
          when(hs && label != ""
            foreach(b boxes
              let((ibx1 iby1 ibx2 iby2)
                ibx1 = caar(b)  iby1 = cadar(b)
                ibx2 = caadr(b) iby2 = cadadr(b)
                cx = (ibx1 + ibx2) / 2.0
                lh = max(0.22 min(0.75 0.16 * max(abs(ibx2 - ibx1) abs(iby2 - iby1))))
                cy = iby2 + lh * 0.65
                errset(geAddHilightLabel(hs list(cx cy) label "centerCenter" "R0" "stick" lh t) nil)))))
        resolved = cons(
          list(kind target color label reverse(names)
               foreach(mapcar b reverse(boxes)
                 list(caar(b) cadar(b) caadr(b) cadadr(b))))
          resolved)))
    vhHilightSets[k] = hsList
    when(vhValidWin(win)
      when(cv && cv~>cellViewType == "maskLayout"
        if(isCallable('leSetStopLevelToMaxHierDepth)
          then errset(leSetStopLevelToMaxHierDepth(win) nil)
          else errset(win~>stopLevel = 31 nil)))
      errset(hiRaiseWindow(win) nil)
      when(zoomToFit && hasUnion
        pad = max(1.5 0.55 * max(abs(ux2 - ux1) abs(uy2 - uy1)))
        errset(hiZoomIn(win list(list(ux1 - pad uy1 - pad) list(ux2 + pad uy2 + pad))) nil))
      errset(hiRedraw(win) nil))
    unless(already || vhValidWin(win)
      errset(dbClose(cv) nil))
    list(lib cell view totalMatched reverse(resolved))
  )
)

procedure(vhQueryRegionRich(lib cell view x1 y1 x2 y2)
  let((already cv ov insts nets layers labels seenI seenN seenL box fx1 fy1 fx2 fy2)
    unless(ddGetObj(lib cell view)
      vhFail("E_SANDBOX" sprintf(nil "Missing view %s/%s/%s" lib cell view)))
    already = dbFindOpenCellView(ddGetObj(lib) cell view)
    cv = or(already dbOpenCellViewByType(lib cell view nil "r"))
    unless(cv
      vhFail("E_SANDBOX" sprintf(nil "Cannot open %s/%s/%s for region query" lib cell view)))
    fx1 = vhToFloat(x1)  fy1 = vhToFloat(y1)
    fx2 = vhToFloat(x2)  fy2 = vhToFloat(y2)
    box = list(list(min(fx1 fx2) min(fy1 fy2))
               list(max(fx1 fx2) max(fy1 fy2)))
    ov = car(errset(dbGetOverlaps(cv box t 4) nil))
    insts = nil  nets = nil  layers = nil  labels = nil
    seenI = makeTable("vhQRRI" nil)
    seenN = makeTable("vhQRRN" nil)
    seenL = makeTable("vhQRRL" nil)
    foreach(item ov
      let((topObj leafObj isHier nm cellN lyr netN cleanL rn)
        if(listp(item) then
          isHier = t
          topObj = car(item)
          leafObj = car(last(item))
        else
          isHier = nil
          topObj = item
          leafObj = item)
        when(topObj && member(topObj~>objType list("inst" "mosaic"))
          nm = topObj~>name
          cellN = topObj~>cellName
          when(stringp(nm) && !seenI[nm]
            seenI[nm] = t
            insts = cons(
              list(
                nm
                or(topObj~>libName "")
                or(cellN "")
                or(topObj~>orient "")
                topObj~>bBox
                or(car(errset(topObj~>vhSchInst nil)) "")
                foreach(mapcar it car(errset(topObj~>instTerms nil))
                  list(it~>name or(car(errset(it~>net~>name nil)) "")))
                when(topObj~>objType == "inst" vhReadInstKeyParams(topObj)))
              insts))
          foreach(it car(errset(topObj~>instTerms nil))
            netN = car(errset(it~>net~>name nil))
            when(stringp(netN) && netN != "" && !seenN[netN]
              seenN[netN] = t
              nets = cons(netN nets))))
        when(leafObj
          lyr = car(errset(leafObj~>layerName nil))
          when(stringp(lyr) && lyr != "" && !seenL[lyr]
            seenL[lyr] = t
            layers = cons(lyr layers))
          unless(isHier
            netN = car(errset(leafObj~>net~>name nil))
            rn = car(errset(leafObj~>vhRouteNet nil))
            when(stringp(netN) && netN != "" && !seenN[netN]
              seenN[netN] = t
              nets = cons(netN nets))
            when(stringp(rn) && rn != "" && !seenN[rn]
              seenN[rn] = t
              nets = cons(rn nets))
            when(leafObj~>objType == "label"
              cleanL = vhCleanLabelText(car(errset(leafObj~>theLabel nil)))
              when(cleanL
                labels = cons(cleanL labels)
                unless(seenN[cleanL]
                  seenN[cleanL] = t
                  nets = cons(cleanL nets))))))))
    unless(already
      errset(dbClose(cv) nil))
    list(reverse(insts) reverse(nets) reverse(layers) reverse(labels))
  )
)

procedure(vhCrossProbeMap(lib cell)
  let((schAl schCv layAl layCv schInsts layInsts schNets layNetShapes)
    schInsts = nil  layInsts = nil  schNets = nil  layNetShapes = nil
    when(ddGetObj(lib cell "schematic")
      schAl = dbFindOpenCellView(ddGetObj(lib) cell "schematic")
      schCv = or(schAl dbOpenCellViewByType(lib cell "schematic" nil "r")))
    when(ddGetObj(lib cell "layout")
      layAl = dbFindOpenCellView(ddGetObj(lib) cell "layout")
      layCv = or(layAl dbOpenCellViewByType(lib cell "layout" nil "r")))
    unwindProtect(
      progn(
        when(schCv
          foreach(inst schCv~>instances
            unless(inst~>libName == "basic" && member(lowerCase(or(inst~>cellName "")) list("ipin" "opin" "iopin"))
              schInsts = cons(
                list(
                  inst~>name
                  or(inst~>libName "")
                  or(inst~>cellName "")
                  inst~>bBox
                  foreach(mapcar it inst~>instTerms list(it~>name or(it~>net~>name "")))
                  vhReadInstKeyParams(inst))
                schInsts)))
          foreach(net schCv~>nets
            let((boxes)
              boxes = nil
              foreach(fig net~>figs
                when(fig~>bBox boxes = cons(fig~>bBox boxes)))
              schNets = cons(list(net~>name reverse(boxes)) schNets))))
        when(layCv
          foreach(inst layCv~>instances
            layInsts = cons(
              list(
                inst~>name
                or(inst~>libName "")
                or(inst~>cellName "")
                inst~>bBox
                or(car(errset(inst~>vhSchInst nil)) "")
                or(inst~>orient ""))
              layInsts))
          foreach(sh layCv~>shapes
            let((rn sn nname)
              rn = car(errset(sh~>vhRouteNet nil))
              sn = car(errset(sh~>net~>name nil))
              nname = cond(
                (stringp(rn) && rn != "" rn)
                (stringp(sn) && sn != "" sn)
                (t nil))
              when(nname && sh~>bBox
                layNetShapes = cons(list(nname sh~>bBox or(sh~>layerName "")) layNetShapes))))
          foreach(term layCv~>terminals
            foreach(pin term~>pins
              foreach(fig pin~>figs
                when(fig~>bBox
                  layNetShapes = cons(list(term~>name fig~>bBox or(fig~>layerName "")) layNetShapes))))))
        list(if(schCv t nil) if(layCv t nil) reverse(schInsts) reverse(layInsts) reverse(schNets) reverse(layNetShapes))
      )
      progn(
        when(schCv && !schAl errset(dbClose(schCv) nil))
        when(layCv && !layAl errset(dbClose(layCv) nil))))
  )
)
