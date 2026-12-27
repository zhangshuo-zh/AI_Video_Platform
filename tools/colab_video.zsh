# Source after the experiment's env.zsh, from its working directory.
typeset -g colab_video_runner="${${(%):-%N}:A:h}/colab_batch.py"

function colab_batch() {
  "$py" -u "$colab_video_runner" "$@"
}

# Continue to the allocation command only when no GPU is assigned.
function reuse_colab_or_allocate() {
  local result=0
  colab_batch check || exit 1
  colab_batch probe "$@" || result=$?
  case $result in
    0) "$py" available.py || exit 4
       colab_batch reuse "$@"
       exit $? ;;
    2) return 0 ;;
    *) exit "$result" ;;
  esac
}
