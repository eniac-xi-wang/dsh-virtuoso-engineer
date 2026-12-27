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
        unless(scratch && tech && techBindTechFile(scratch tech)
            && techGetTechLibName(scratch) == tech
          vhFail("E_SANDBOX" "Cannot bind source technology to Scratch"))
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

procedure(vhAssertClosed(lib cell view)
  when(exists(cv dbGetOpenCellViews()
      cv~>libName == lib && cv~>cellName == cell && cv~>viewName == view)
    vhFail("E_LOCK" sprintf(nil "Close %s/%s/%s first" lib cell view)))
)

procedure(vhCounter(lib cell view)
  let((cv)
    vhAssertClosed(lib cell view)
    cv = vhOpenRead(lib cell view)
    unwindProtect(dbGetCellViewCounter(cv) dbClose(cv))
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
