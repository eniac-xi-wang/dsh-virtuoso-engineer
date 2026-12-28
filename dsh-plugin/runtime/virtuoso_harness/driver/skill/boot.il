; IC618 write-protects built-in UI functions. Reject dialog calls before
; evaluation in agent mode, and cancel unexpected forms while agent controls the CIW.
vhControlMode = or(getShellEnvVar("VH_CONTROL_MODE") "agent")
vhDisplayMode = or(getShellEnvVar("VH_DISPLAY_MODE") "headless")

procedure(vhWatchForms()
  let((form)
    when(vhControlMode != "human"
      errset(
        progn(
          form = hiGetCurrentForm()
          when(form && hiIsFormDisplayed(form)
            warn("vh: cancelling unexpected form in private agent session\n")
            hiFormCancel(form))
        ) nil))
    hiRegTimer("vhWatchForms()" 5)
  )
)
vhWatchForms()

; Check explicit display calls before any part of the block runs.
procedure(vhHasDisplayCall(form)
  !atom(form) &&
    ((symbolp(car(form)) && rexMatchp("^hiDisplay" symbolToString(car(form))))
     || exists(part form vhHasDisplayCall(part)))
)

procedure(vhSafeEval(text)
  let((forms answer)
    ; evalstring reads one form. A real newline ends any trailing line comment.
    text = strcat("(progn " text sprintf(nil "%c" intToChar(10)) ")")
    forms = errset(linereadstring(text) nil)
    cond(
      (!forms list("error" sprintf(nil "%L" errset.errset)))
      (vhControlMode != "human" && vhHasDisplayCall(car(forms))
        warn("vh: blocked hiDisplay call in agent session\n")
        list("blocked" "hiDisplay calls are unavailable in agent mode"))
      (t
        answer = errset(evalstring(text) nil)
        if(answer then list("ok" car(answer))
           else list("error" sprintf(nil "%L" errset.errset))))
    )
  )
)

load(getShellEnvVar("VH_INSPECT_IL"))
load(getShellEnvVar("VH_BRIDGE_IL"))
