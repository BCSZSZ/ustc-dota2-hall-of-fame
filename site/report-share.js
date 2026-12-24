// The yearly title as one picture to save and send: drawn on a canvas, because a page can't be photographed from inside.

const WIDTH = 1080;
const HEIGHT = 1440;
const GOLD = "#ffd56b";
const PALE = "#fff0b8";
const DEEP = "#7d0014";
const BRUSH = '"Ma Shan Zheng", "Kaiti SC", "STKaiti", "KaiTi", serif';
const SANS = '"PingFang SC", "Microsoft YaHei", "Noto Sans CJK SC", Arial, sans-serif';

// The largest size up to `size` at which the text fits the width.
function fit(ctx, text, size, width, font) {
  ctx.font = font(size);
  const wide = ctx.measureText(text).width;
  ctx.font = font(wide > width ? (size * width) / wide : size);
}

function line(ctx, text, y, { size, color, weight = 400, width = 900 }) {
  fit(ctx, text, size, width, (px) => `${weight} ${px}px ${SANS}`);
  ctx.fillStyle = color;
  ctx.fillText(text, WIDTH / 2, y);
}

// Brush characters from top to bottom, spread evenly over the height.
function column(ctx, text, x, top, height, size, color) {
  ctx.font = `${size}px ${BRUSH}`;
  ctx.fillStyle = color;
  [...text].forEach((char, index, all) => ctx.fillText(char, x, top + (height * (index + 0.5)) / all.length));
}

function paper(ctx) {
  const glow = ctx.createRadialGradient(WIDTH / 2, HEIGHT * 0.3, 0, WIDTH / 2, HEIGHT * 0.3, HEIGHT * 0.85);
  glow.addColorStop(0, "#d61f2f");
  glow.addColorStop(0.5, "#b80f1f");
  glow.addColorStop(1, "#93001a");
  ctx.fillStyle = glow;
  ctx.fillRect(0, 0, WIDTH, HEIGHT);
  // Gold flecks, the same ones every time: a small fixed-seed generator.
  let seed = 2026;
  const random = () => (seed = (seed * 16807) % 2147483647) / 2147483647;
  ctx.fillStyle = GOLD;
  for (let i = 0; i < 150; i += 1) {
    const [x, y, r] = [random() * WIDTH, random() * HEIGHT, 1.5 + random() * 4];
    ctx.globalAlpha = 0.3 + random() * 0.5;
    ctx.beginPath();
    for (let corner = 0; corner < 5; corner += 1) {
      const angle = (corner + random() * 0.6) * ((Math.PI * 2) / 5);
      ctx.lineTo(x + r * Math.cos(angle), y + r * 0.8 * Math.sin(angle));
    }
    ctx.fill();
  }
  ctx.globalAlpha = 1;
  ctx.strokeStyle = GOLD;
  for (const [inset, width] of [[36, 5], [48, 2]]) {
    ctx.lineWidth = width;
    ctx.strokeRect(inset, inset, WIDTH - inset * 2, HEIGHT - inset * 2);
  }
}

// `couplet` is the board's verse, split at its comma: the first half hangs on the right, as on a door.
export async function titlePicture({ kicker, name, title, detail, couplet, facts, address }) {
  const halves = couplet.split("，");
  await document.fonts.load(`100px ${BRUSH}`, [title.group, title.name, ...halves].join("")).catch(() => {});
  const canvas = document.createElement("canvas");
  [canvas.width, canvas.height] = [WIDTH, HEIGHT];
  const ctx = canvas.getContext("2d");
  ctx.textAlign = "center";
  ctx.textBaseline = "middle";
  paper(ctx);
  line(ctx, kicker, 122, { size: 40, color: GOLD });
  line(ctx, name, 200, { size: 66, color: PALE, weight: 700 });

  const [top, height] = [290, 640];
  for (const [text, x] of [[halves[0], 900], [halves[1], 180]]) {
    ctx.fillStyle = DEEP;
    ctx.fillRect(x - 62, top + 30, 124, height - 60);
    ctx.strokeStyle = GOLD;
    ctx.lineWidth = 3;
    ctx.strokeRect(x - 54, top + 38, 108, height - 76);
    column(ctx, text, x, top + 56, height - 112, 84, GOLD);
  }

  const [left, width] = [WIDTH / 2 - 170, 340];
  ctx.fillStyle = "#3d000a66";
  ctx.fillRect(left + 10, top + 22, width, height);
  ctx.fillStyle = GOLD;
  ctx.fillRect(left, top, width, height);
  ctx.fillStyle = DEEP;
  ctx.fillRect(left - 12, top - 14, width + 24, 14);
  ctx.fillRect(left - 12, top + height, width + 24, 14);
  ctx.strokeStyle = DEEP;
  ctx.lineWidth = 4;
  ctx.strokeRect(left + 16, top + 16, width - 32, height - 32);
  ctx.fillStyle = "#a50f1c";
  ctx.fillRect(left + width - 100, top + 36, 64, 150);
  column(ctx, title.group, left + width - 68, top + 44, 134, 54, PALE);
  const length = [...title.name].length;
  const size = Math.min(160, 560 / length);
  const tall = Math.min(580, size * 1.12 * length);
  column(ctx, title.name, left + 122, top + (height - tall) / 2, tall, size, "#8b0015");

  line(ctx, title.line, 1002, { size: 46, color: PALE, weight: 700, width: 920 });
  line(ctx, detail, 1070, { size: 34, color: GOLD });
  facts.forEach(([value, label], index) => {
    const x = (WIDTH * (index + 1)) / (facts.length + 1);
    ctx.fillStyle = GOLD;
    fit(ctx, value, 88, 250, (px) => `900 ${px}px Arial, ${SANS}`);
    ctx.fillText(value, x, 1190);
    ctx.fillStyle = PALE;
    ctx.font = `400 32px ${SANS}`;
    ctx.fillText(label, x, 1258);
  });
  line(ctx, address, 1346, { size: 28, color: "#ffe3a3" });
  // A data address, not a blob one: WeChat can only save the former by a long press.
  return canvas.toDataURL("image/jpeg", 0.92);
}
