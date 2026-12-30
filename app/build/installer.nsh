!macro customUnInstall
  ${ifNot} ${isUpdated}
    IfSilent skip_data_delete
    MessageBox MB_YESNO|MB_ICONQUESTION|MB_DEFBUTTON2 "Do you also want to delete your saved OpenWing data (API keys, resume, and session history)?" /SD IDNO IDNO skip_data_delete
    RMDir /r "$APPDATA\OpenWing"
    skip_data_delete:
  ${endIf}
!macroend
