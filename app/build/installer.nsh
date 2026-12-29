!macro customUnInstall
  MessageBox MB_YESNO|MB_ICONQUESTION "Do you also want to delete your saved OpenWing data (API keys, resume, and session history)?" IDNO skip_data_delete
    RMDir /r "$APPDATA\OpenWing"
  skip_data_delete:
!macroend
