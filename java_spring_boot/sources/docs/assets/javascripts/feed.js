// Lọc thẻ bài viết trên trang chủ theo phần (chạy lại mỗi lần Material tải trang)
document$.subscribe(function () {
  var feed = document.querySelector(".feed");
  if (!feed) return;

  var chips = feed.querySelectorAll(".chip");
  var cards = feed.querySelectorAll(".feed-card");

  chips.forEach(function (chip) {
    chip.addEventListener("click", function () {
      var filter = chip.dataset.filter;
      chips.forEach(function (c) { c.classList.toggle("is-active", c === chip); });
      cards.forEach(function (card) {
        card.hidden = filter !== "all" && card.dataset.part !== filter;
      });
    });
  });
});
