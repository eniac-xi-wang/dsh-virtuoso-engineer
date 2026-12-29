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

; CDF normalizes numeric strings on assignment, e.g. "2000" to "2K".
; Keep expressions literal and let Cadence interpret engineering suffixes.
procedure(vhAssignedValue(p requested)
  let((number)
    unless(equal(p~>value requested) ||
        (p~>parseAsNumber && stringp(requested) && stringp(p~>value)
          && numberp(number = car(errset(cdfParseFloatString(requested) nil)))
          && equal(number car(errset(cdfParseFloatString(p~>value) nil))))
      vhFail("E_CDF_VERIFY" sprintf(nil "CDF rejected %s = %L" p~>name requested)))
    p~>value
  )
)

; The callback expects these three dynamic bindings just as in the CDF form.
procedure(vhChange(cv name param raw)
  let((inst cellCDF instCDF saved p before value cb cdfgData cdfgForm)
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
        unless(equal(p~>value value)
          vhFail("E_CDF_VERIFY" sprintf(nil "%s/%s requested %L, CDF returned %L"
            name param value p~>value)))
        unless(errset(cdfUpdateInstParam(inst) nil)
          vhFail("E_CDF_VERIFY" sprintf(nil "cdfUpdateInstParam failed for %s/%s: %L"
            name param errset.errset)))
      )
      foreach(pair saved car(pair)~>value = cadr(pair))
    )
    list(name param before value cb && cb != "")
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
      unless(p && equal(p~>value cadddr(row))
        vhFail("E_CDF_VERIFY" sprintf(nil "CDF readback mismatch for %s/%s" car(row) cadr(row))))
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
  let((cv expected pending actual)
    cv = vhWritable(lib cell view)
    unwindProtect(
      progn(
        expected = foreach(mapcar ch changes vhChange(cv car(ch) cadr(ch) caddr(ch)))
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
  setof(w hiGetWindowList() car(errset(hiGetWindowType(w) nil)) == "graphics")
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
  let((cv)
    when(vhGuiActive()
      foreach(w vhGraphicWindows()
        cv = car(errset(geGetEditCellView(w) nil))
        when(cv && cv~>libName == lib && cv~>cellName == cell && cv~>viewName == view
            && !dbIsCellViewModified(cv)
            && (cv~>mode == "r" || vhControlMode != "human")
          vhSavedBBox = car(errset(hiGetAbsWindowScreenBBox(w) nil))
          when(w == vhPreviewWin vhPreviewWin = nil)
          errset(hiCloseWindow(w) nil))))
    foreach(open dbGetOpenCellViews()
      when(open~>libName == lib && open~>cellName == cell && open~>viewName == view
          && !dbIsCellViewModified(open)
          && (open~>mode == "r" || vhControlMode != "human")
        errset(dbClose(open) nil)))
  )
)

procedure(vhFocusView(lib cell view instName)
  let((win cv inst existing vt opened)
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
        vhFitWindow(win)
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
            unless(car(errset(geChangeEditMode("r" w) nil))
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
    open = car(setof(c dbGetOpenCellViews()
      c~>libName == lib && c~>cellName == cell && c~>viewName == view))
    if(open && open~>mode == "r" && !dbIsCellViewModified(open) then
      dbGetCellViewCounter(open)
    else
      vhAssertClosed(lib cell view)
      cv = vhOpenRead(lib cell view)
      unwindProtect(dbGetCellViewCounter(cv) dbClose(cv)))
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
