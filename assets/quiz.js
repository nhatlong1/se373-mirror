/* Reusable quiz widget for the teaching workspace.
   Markup:
   <div class="q" data-feedback-ok="..." data-feedback-no="...">
     <p>Question?</p>
     <div class="options">
       <button data-correct="false">A</button>
       <button data-correct="true">B</button>
     </div>
     <div class="feedback" aria-live="polite"></div>
   </div>
*/
(function () {
  "use strict";

  function wireQuestion(question) {
    var options = question.querySelector(".options");
    var feedback = question.querySelector(".feedback");
    if (!options || !feedback) return;

    options.addEventListener("click", function (event) {
      var button = event.target.closest("button");
      if (!button || !options.contains(button)) return;

      var isCorrect = button.getAttribute("data-correct") === "true";
      var okText =
        question.getAttribute("data-feedback-ok") ||
        "Đúng. Bạn có thể giải thích lại bằng lời của mình chứ?";
      var noText =
        question.getAttribute("data-feedback-no") ||
        "Chưa đúng. Đọc lại đoạn liên quan rồi thử lại nhé.";

      options.querySelectorAll("button").forEach(function (item) {
        item.classList.remove("correct", "wrong");
        item.removeAttribute("aria-pressed");
      });

      button.classList.add(isCorrect ? "correct" : "wrong");
      button.setAttribute("aria-pressed", "true");
      feedback.textContent = isCorrect ? okText : noText;
      feedback.className = "feedback " + (isCorrect ? "ok" : "no");
    });
  }

  function init() {
    document.querySelectorAll(".quiz .q").forEach(wireQuestion);
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", init);
  } else {
    init();
  }
})();